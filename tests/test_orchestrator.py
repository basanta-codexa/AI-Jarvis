import asyncio
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import ai_jarvis.core.orchestrator as orchestrator_module
from ai_jarvis.config import settings
from ai_jarvis.core.orchestrator import JarvisOrchestrator
from ai_jarvis.skills.base import SkillResult
from ai_jarvis.core.tools import ToolRegistry, ToolSpec
from ai_jarvis.voice.wake_word import WakeResult


@pytest.fixture(autouse=True)
def no_wikipedia_network(monkeypatch):
    """No test may make a real network request; override per test if needed."""
    monkeypatch.setattr(orchestrator_module, "wikipedia_summary", lambda query: None)
    monkeypatch.setattr(orchestrator_module, "wikipedia_search", lambda query, limit=3: None)
    monkeypatch.setattr(orchestrator_module, "duckduckgo_answer", lambda query: None)
    monkeypatch.setattr(orchestrator_module, "web_results", lambda query, limit=3: None)


def make_orchestrator(skill=None):
    orchestrator = JarvisOrchestrator.__new__(JarvisOrchestrator)
    orchestrator.on_message = Mock()
    orchestrator.memory = SimpleNamespace(
        add_message=Mock(),
        get_recent=Mock(return_value=[]),
        recall=Mock(return_value=[]),
        remember=Mock(return_value="Noted"),
    )
    orchestrator.tts = SimpleNamespace(speak=Mock())
    orchestrator.plugins = SimpleNamespace(
        find_skill=Mock(return_value=(object(), skill) if skill else None)
    )
    return orchestrator


def test_process_routes_skill_and_speaks_response():
    async def execute(_command, _text):
        return SkillResult(success=True, response="Done.")

    skill = SimpleNamespace(name="example", execute=execute)
    orchestrator = make_orchestrator(skill)

    response = asyncio.run(orchestrator.process("  run task  "))

    assert response == "Done."
    assert orchestrator.memory.add_message.call_args_list[0].args == (
        "user",
        "run task",
    )
    assert orchestrator.memory.add_message.call_args_list[1].args == (
        "jarvis",
        "Done.",
    )
    orchestrator.tts.speak.assert_called_once_with("Done.")
    assert orchestrator.on_message.call_args_list[0].args == ("user", "run task")
    assert orchestrator.on_message.call_args_list[1].args == ("jarvis", "Done.")


def test_process_auto_saves_durable_self_statement():
    orchestrator = make_orchestrator()

    async def fallback(_text):
        return "Noted."

    orchestrator._ai_fallback = fallback
    asyncio.run(orchestrator.process("my favourite tea is jasmine"))

    orchestrator.memory.remember.assert_called_once_with(
        "My favourite tea is jasmine."
    )


def test_process_does_not_auto_save_questions():
    orchestrator = make_orchestrator()

    async def fallback(_text):
        return "Jasmine, I think."

    orchestrator._ai_fallback = fallback
    asyncio.run(orchestrator.process("what is my favourite tea?"))

    orchestrator.memory.remember.assert_not_called()


def test_process_executes_skill_named_ai_when_it_has_a_command():
    async def execute(_command, _text):
        return SkillResult(success=True, response="From the AI skill.")

    skill = SimpleNamespace(name="ai", execute=execute)
    orchestrator = make_orchestrator(skill)
    orchestrator.plugins.find_skill.return_value = (
        SimpleNamespace(pattern=r".+"), skill,
    )

    response = asyncio.run(orchestrator.process("hello"))

    assert response == "From the AI skill."
    orchestrator.tts.speak.assert_called_once_with("From the AI skill.")


def test_process_does_not_speak_when_skill_disables_speech():
    async def execute(_command, _text):
        return SkillResult(success=False, response="The command failed.", speak=False)

    orchestrator = make_orchestrator(
        SimpleNamespace(name="example", execute=execute)
    )

    response = asyncio.run(orchestrator.process("run task"))

    assert response == "The command failed."
    orchestrator.tts.speak.assert_not_called()


def test_process_uses_ai_fallback_when_no_skill_matches():
    orchestrator = make_orchestrator()

    async def fallback(text):
        return f"Offline answer for: {text}"

    orchestrator._ai_fallback = fallback
    response = asyncio.run(orchestrator.process("  explain Python  "))

    assert response == "Offline answer for: explain Python"
    orchestrator.tts.speak.assert_called_once_with(response)


def test_process_ignores_empty_input():
    orchestrator = make_orchestrator()

    assert asyncio.run(orchestrator.process("  \n")) == ""
    orchestrator.memory.add_message.assert_not_called()
    orchestrator.tts.speak.assert_not_called()
    orchestrator.on_message.assert_not_called()


def _patch_async_client(monkeypatch, content="An answer."):
    """Install a fake AsyncOpenAI that records the request kwargs."""
    request = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content))]
    )
    create = Mock()

    async def create_response(**kwargs):
        create(**kwargs)
        return request

    async def close_client():
        pass

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_response)),
        close=close_client,
    )
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", Mock(return_value=client))
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")
    return create


def _tool_response(call_id, name, arguments, content=None):
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=content,
        tool_calls=[SimpleNamespace(
            id=call_id,
            function=SimpleNamespace(name=name, arguments=arguments),
        )],
    ))])


def _patch_sequential_client(monkeypatch, responses):
    """Fake client returning *responses* in order; returns recorded calls."""
    calls = []
    queue = list(responses)

    async def create_response(**kwargs):
        calls.append(kwargs)
        return queue.pop(0)

    async def close_client():
        pass

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_response)),
        close=close_client,
    )
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", Mock(return_value=client))
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")
    return calls


def test_ai_fallback_grounds_answer_in_relevant_memories(monkeypatch):
    create = _patch_async_client(monkeypatch)
    orchestrator = make_orchestrator()
    orchestrator.memory.recall.return_value = ["My favourite tea is jasmine."]

    asyncio.run(orchestrator._ai_fallback("What tea do I like?"))

    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "What you know about the user" in system_prompt
    assert "- My favourite tea is jasmine." in system_prompt
    orchestrator.memory.recall.assert_called_once_with("What tea do I like?", n=3)


def test_ai_fallback_sends_tool_schemas_when_registry_present(monkeypatch):
    create = _patch_async_client(monkeypatch)
    registry = ToolRegistry()
    registry.register(ToolSpec("get_time", "Get the time.", {}, lambda: "now"))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    asyncio.run(orchestrator._ai_fallback("Hello"))

    assert create.call_args.kwargs["tools"] == registry.schemas()
    assert "Use your tools when they fit" in create.call_args.kwargs["messages"][0]["content"]
    # Personal-memory tools must not be used for general knowledge (observed
    # with llama3.2:3b answering a moon question by recalling user memories).
    prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "recall_facts is ONLY for questions about the user personally" in prompt
    assert "never for general knowledge" in prompt


def test_ai_fallback_does_not_send_tools_when_no_registry(monkeypatch):
    create = _patch_async_client(monkeypatch)
    orchestrator = make_orchestrator()  # __new__ — no tools attribute

    asyncio.run(orchestrator._ai_fallback("Hello"))

    assert "tools" not in create.call_args.kwargs
    assert "Use your tools when they fit" not in create.call_args.kwargs["messages"][0]["content"]


def test_ai_fallback_executes_tool_call_then_returns_final_answer(monkeypatch):
    first = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content=None,
        tool_calls=[SimpleNamespace(
            id="call_1",
            function=SimpleNamespace(name="remember_fact", arguments='{"fact": "I like tea"}'),
        )],
    ))])
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="Noted, I'll remember that.", tool_calls=None,
    ))])
    calls = []

    async def create_response(**kwargs):
        calls.append(kwargs)
        return first if len(calls) == 1 else final

    async def close_client():
        pass

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_response)),
        close=close_client,
    )
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", Mock(return_value=client))
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")

    registry = ToolRegistry()
    handler = Mock(return_value="Locked into memory: I like tea")
    registry.register(ToolSpec("remember_fact", "Save a fact.", {}, handler))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    answer = asyncio.run(orchestrator._ai_fallback("Remember that I like tea"))

    assert answer == "Noted, I'll remember that."
    assert len(calls) == 2
    handler.assert_called_once_with(fact="I like tea")
    second_messages = calls[1]["messages"]
    assert any(
        m.get("role") == "tool" and m.get("content") == "Locked into memory: I like tea"
        for m in second_messages
    )
    assert any(m.get("role") == "assistant" and m.get("tool_calls") for m in second_messages)


def test_ai_fallback_chains_two_tool_rounds(monkeypatch):
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="Done: found Maheswar and sent good morning.", tool_calls=None,
    ))])
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "whatsapp_find", '{"name": "maheswar"}'),
        _tool_response("c2", "whatsapp_send", '{"message": "good morning"}'),
        final,
    ])
    order = []
    registry = ToolRegistry()
    registry.register(ToolSpec("whatsapp_find", "Find chat.", {},
        lambda name: order.append(("find", name)) or "chat open"))
    registry.register(ToolSpec("whatsapp_send", "Send message.", {},
        lambda message: order.append(("send", message)) or "sent"))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    answer = asyncio.run(
        orchestrator._ai_fallback("send good morning to maheswar on whatsapp")
    )

    assert answer.startswith("Done:")
    assert order == [("find", "maheswar"), ("send", "good morning")]
    assert len(calls) == 3
    system_notes = [
        call.args for call in orchestrator.on_message.call_args_list
        if call.args and call.args[0] == "system"
    ]
    assert any(n[1].startswith("Tool executed: whatsapp_find (") for n in system_notes)
    assert any(n[1].startswith("Tool executed: whatsapp_send (") for n in system_notes)


def test_ai_fallback_never_executes_identical_tool_call_twice(monkeypatch):
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="Already saved.", tool_calls=None,
    ))])
    args = '{"fact": "I like tea"}'
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "remember_fact", args),
        _tool_response("c2", "remember_fact", args),   # exact repeat
        final,
    ])
    handler = Mock(return_value="Noted")
    registry = ToolRegistry()
    registry.register(ToolSpec("remember_fact", "Save fact.", {}, handler))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    answer = asyncio.run(orchestrator._ai_fallback("remember I like tea"))

    assert answer == "Already saved."
    handler.assert_called_once_with(fact="I like tea")
    assert len(calls) == 3
    tool_messages = [
        m for m in calls[-1]["messages"] if m.get("role") == "tool"
    ]
    assert any("Skipped" in m["content"] for m in tool_messages)
    system_notes = [
        call.args for call in orchestrator.on_message.call_args_list
        if call.args and call.args[0] == "system"
    ]
    assert any(n[1].startswith("Tool executed: remember_fact (") for n in system_notes)
    assert ("system", "Tool skipped (duplicate): remember_fact") in system_notes


def _approval_scenario(monkeypatch, approved):
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="Understood, I did not send it.", tool_calls=None,
    ))])
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "whatsapp_send", '{"message": "hello"}'),
        final,
    ])
    handler = Mock(return_value="sent")
    registry = ToolRegistry()
    registry.register(ToolSpec(
        "whatsapp_send", "Send.", {}, handler, requires_approval=True,
    ))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry
    orchestrator.approval_callback = Mock(return_value=approved)
    return orchestrator, handler, calls


def test_approval_callback_denial_skips_consequential_tool(monkeypatch):
    orchestrator, handler, calls = _approval_scenario(monkeypatch, approved=False)

    asyncio.run(orchestrator._ai_fallback("send hello on whatsapp"))

    handler.assert_not_called()
    orchestrator.approval_callback.assert_called_once_with(
        "whatsapp_send", {"message": "hello"}
    )
    system_notes = [c.args for c in orchestrator.on_message.call_args_list]
    assert ("system", "Tool skipped (not approved): whatsapp_send") in system_notes
    assert len(calls) == 2


def test_approval_callback_grant_allows_consequential_tool(monkeypatch):
    orchestrator, handler, _calls = _approval_scenario(monkeypatch, approved=True)

    asyncio.run(orchestrator._ai_fallback("send hello on whatsapp"))

    handler.assert_called_once_with(message="hello")


def test_ai_fallback_tolerates_malformed_tool_arguments(monkeypatch):
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="Handled.", tool_calls=None,
    ))])
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "remember_fact", "not-json{{"),
        final,
    ])
    handler = Mock(return_value="ok")
    registry = ToolRegistry()
    registry.register(ToolSpec("remember_fact", "Save fact.", {}, handler))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    answer = asyncio.run(orchestrator._ai_fallback("remember something"))

    assert answer == "Handled."
    handler.assert_called_once_with()  # malformed JSON degraded to {}
    assert len(calls) == 2


def test_ai_fallback_tolerates_unknown_tool_name(monkeypatch):
    final = SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(
        content="I cannot fly.", tool_calls=None,
    ))])
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "fly_to_moon", "{}"),
        final,
    ])
    registry = ToolRegistry()
    registry.register(ToolSpec("ping", "Ping.", {}, lambda: "pong"))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry

    answer = asyncio.run(orchestrator._ai_fallback("fly to the moon"))

    assert answer == "I cannot fly."
    tool_messages = [m for m in calls[-1]["messages"] if m.get("role") == "tool"]
    assert "Unknown tool: fly_to_moon" in tool_messages[0]["content"]


def test_ai_fallback_stops_after_two_tool_rounds(monkeypatch):
    calls = _patch_sequential_client(monkeypatch, [
        _tool_response("c1", "remember_fact", '{"fact": "a"}'),
        _tool_response("c2", "remember_fact", '{"fact": "b"}'),
        _tool_response("c3", "remember_fact", '{"fact": "c"}'),  # never final
    ])
    handler = Mock(return_value="ok")
    registry = ToolRegistry()
    registry.register(ToolSpec("remember_fact", "Save fact.", {}, handler))
    orchestrator = make_orchestrator()
    orchestrator.tools = registry
    orchestrator._offline_response = Mock(return_value="Offline cap.")

    answer = asyncio.run(orchestrator._ai_fallback("keep saving facts"))

    # Third request still only wants another tool: cap stops the loop and
    # the deterministic offline fallback answers instead of spinning.
    assert answer == "Offline cap."
    assert handler.call_count == 2
    assert len(calls) == 3


def test_ai_fallback_adds_wikipedia_reference_for_lookup_questions(monkeypatch):
    create = _patch_async_client(monkeypatch)
    looked_up = []
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_summary",
        lambda query: looked_up.append(query) or "Python is a programming language.",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("What is Python?"))

    assert looked_up == ["Python"]
    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "Verified reference" in system_prompt
    assert "Python is a programming language." in system_prompt


def test_lookup_trigger_covers_common_natural_phrasings(monkeypatch):
    _patch_async_client(monkeypatch)
    looked_up = []
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_summary",
        lambda query: looked_up.append(query) or None,
    )
    orchestrator = make_orchestrator()

    phrasings = {
        "What's quantum computing?": "quantum computing",
        "I'm curious about black holes": "black holes",
        "info on the Roman Empire": "the Roman Empire",
        "details about coffee": "coffee",
        "learn about bees": "bees",
        "define serendipity": "serendipity",
    }
    for question, expected in phrasings.items():
        asyncio.run(orchestrator._ai_fallback(question))

    assert looked_up == list(phrasings.values())


def test_factual_question_is_grounded_via_search(monkeypatch):
    create = _patch_async_client(monkeypatch)
    searched = []
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_search",
        lambda query, limit=3: searched.append(query)
        or "MS Dhoni: Former India captain retires from IPL's Chennai Super Kings.",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("did dhoni retire from ipl"))

    assert searched == ["dhoni retire from ipl"]
    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "Related Wikipedia articles about dhoni retire from ipl" in system_prompt
    assert "retires from IPL" in system_prompt


def test_conversational_question_does_not_trigger_lookup(monkeypatch):
    looked_up = []
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_search",
        lambda query, limit=3: looked_up.append(query) or None,
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("how are you"))

    assert looked_up == []


def test_ai_fallback_uses_wikipedia_search_when_no_exact_article(monkeypatch):
    create = _patch_async_client(monkeypatch)
    searched = []
    monkeypatch.setattr(orchestrator_module, "wikipedia_summary", lambda query: None)
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_search",
        lambda query, limit=3: searched.append((query, limit))
        or "Quantum computing: Uses qubits.",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("What is quantum computing?"))

    assert searched == [("quantum computing", 3)]
    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "Related Wikipedia articles about quantum computing" in system_prompt
    assert "Uses qubits." in system_prompt


def test_ai_fallback_uses_live_web_results_as_final_fallback(monkeypatch):
    create = _patch_async_client(monkeypatch)
    fetched = []
    monkeypatch.setattr(orchestrator_module, "wikipedia_summary", lambda query: None)
    monkeypatch.setattr(orchestrator_module, "wikipedia_search", lambda query, limit=3: None)
    monkeypatch.setattr(orchestrator_module, "duckduckgo_answer", lambda query: None)
    monkeypatch.setattr(
        orchestrator_module,
        "web_results",
        lambda query, limit=3: fetched.append((query, limit))
        or "Result One: A live snippet about current events.",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("latest ipl news"))

    assert fetched == [("ipl news", 3)]
    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "Live web results about ipl news" in system_prompt
    assert "A live snippet about current events." in system_prompt


def test_ai_fallback_uses_duckduckgo_as_final_lookup_fallback(monkeypatch):
    create = _patch_async_client(monkeypatch)
    looked_up = []
    monkeypatch.setattr(orchestrator_module, "wikipedia_summary", lambda query: None)
    monkeypatch.setattr(orchestrator_module, "wikipedia_search", lambda query, limit=3: None)
    monkeypatch.setattr(
        orchestrator_module,
        "duckduckgo_answer",
        lambda query: looked_up.append(query) or "42",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("What is the answer?"))

    assert looked_up == ["the answer"]
    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "Quick answer about the answer: 42" in system_prompt


def test_ai_fallback_skips_lookup_for_non_lookup_questions(monkeypatch):
    create = _patch_async_client(monkeypatch)
    looked_up = []
    monkeypatch.setattr(
        orchestrator_module,
        "wikipedia_summary",
        lambda query: looked_up.append(query) or "should not be used",
    )
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("How can I stay productive?"))

    assert looked_up == []
    assert "Verified reference" not in create.call_args.kwargs["messages"][0]["content"]


def test_ai_fallback_includes_current_local_datetime(monkeypatch):
    from datetime import datetime

    create = _patch_async_client(monkeypatch)
    orchestrator = make_orchestrator()

    asyncio.run(orchestrator._ai_fallback("Is it a weekday?"))

    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "The current local date and time is" in system_prompt
    assert str(datetime.now().year) in system_prompt


def test_ai_fallback_ignores_empty_memory_results(monkeypatch):
    create = _patch_async_client(monkeypatch)
    orchestrator = make_orchestrator()
    orchestrator.memory.recall.return_value = ["No relevant memories found."]

    asyncio.run(orchestrator._ai_fallback("Hello"))

    system_prompt = create.call_args.kwargs["messages"][0]["content"]
    assert "What you know about the user" not in system_prompt


def test_ai_fallback_survives_memory_failure(monkeypatch):
    create = _patch_async_client(monkeypatch)
    orchestrator = make_orchestrator()
    orchestrator.memory.recall.side_effect = RuntimeError("vector store locked")

    assert asyncio.run(orchestrator._ai_fallback("Hello")) == "An answer."
    assert create.called


def test_ai_fallback_uses_async_client_and_deduplicates_current_message(monkeypatch):
    orchestrator = make_orchestrator()
    orchestrator.memory.get_recent.return_value = [
        {"role": "user", "content": "What is Python?"},
    ]
    request = SimpleNamespace(
        choices=[
            SimpleNamespace(
                message=SimpleNamespace(content="Python is a programming language.")
            )
        ]
    )
    create = Mock()

    async def create_response(**kwargs):
        create(**kwargs)
        return request

    close = Mock()

    async def close_client():
        close()

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=create_response)
        ),
        close=close_client,
    )
    client_init = Mock(return_value=client)
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", client_init)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "AI_REQUEST_TIMEOUT", 12)
    monkeypatch.setattr(settings, "AI_MAX_RETRIES", 2)

    response = asyncio.run(orchestrator._ai_fallback("What is Python?"))

    assert response == "Python is a programming language."
    client_init.assert_called_once_with(
        api_key="test-key",
        base_url=settings.OPENAI_BASE_URL,
        timeout=12,
        max_retries=2,
    )
    assert [message["content"] for message in create.call_args.kwargs["messages"]].count(
        "What is Python?"
    ) == 1
    close.assert_called_once()


def test_ai_fallback_reports_provider_error_and_uses_offline_response(monkeypatch):
    orchestrator = make_orchestrator()
    events = []
    orchestrator.on_message = Mock(side_effect=lambda *event: events.append(event))
    closed = Mock()

    class ProviderError(Exception):
        pass

    async def fail_request(**_kwargs):
        raise ProviderError("provider unavailable")

    async def close_client():
        closed()

    client = SimpleNamespace(
        chat=SimpleNamespace(
            completions=SimpleNamespace(create=fail_request)
        ),
        close=close_client,
    )
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", Mock(return_value=client))
    monkeypatch.setattr(orchestrator_module, "APIError", ProviderError)
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "test-key")
    orchestrator._offline_response = Mock(return_value="Offline answer.")

    response = asyncio.run(orchestrator._ai_fallback("Explain Python"))

    assert response == "Offline answer."
    assert events == [
        ("error", "AI provider request failed (ProviderError); using offline responses.")
    ]
    orchestrator._offline_response.assert_called_once_with("Explain Python")
    closed.assert_called_once()


def test_ai_fallback_reports_unconfigured_provider(monkeypatch):
    orchestrator = make_orchestrator()
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    # Pin a cloud provider: with a local .env set to ollama, an empty key
    # alone no longer means "unconfigured" (and would hit the real model).
    monkeypatch.setattr(settings, "AI_PROVIDER", "openai")
    orchestrator._offline_response = Mock(return_value="Offline answer.")

    response = asyncio.run(orchestrator._ai_fallback("Explain Python"))

    assert response == "Offline answer."
    orchestrator.on_message.assert_called_once_with(
        "system",
        "AI provider is not configured; using offline responses.",
    )
    orchestrator._offline_response.assert_called_once_with("Explain Python")


def test_ai_fallback_uses_ollama_without_any_api_key(monkeypatch):
    orchestrator = make_orchestrator()
    request = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content="Local answer."))]
    )

    async def create_response(**_kwargs):
        return request

    async def close_client():
        pass

    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create_response)),
        close=close_client,
    )
    client_init = Mock(return_value=client)
    monkeypatch.setattr(orchestrator_module, "AsyncOpenAI", client_init)
    # Free local brain: provider=ollama and NO key/credits at all.
    monkeypatch.setattr(settings, "OPENAI_API_KEY", "")
    monkeypatch.setattr(settings, "AI_PROVIDER", "ollama")
    monkeypatch.setattr(settings, "OPENAI_BASE_URL", settings.OPENAI_BASE_URL_OLLAMA)

    response = asyncio.run(orchestrator._ai_fallback("Explain Python"))

    assert response == "Local answer."
    assert client_init.call_args.kwargs["api_key"] == "ollama"
    assert client_init.call_args.kwargs["base_url"] == "http://127.0.0.1:11434/v1"


def test_offline_message_is_provider_aware(monkeypatch):
    orchestrator = make_orchestrator()

    monkeypatch.setattr(settings, "AI_PROVIDER", "ollama")
    ollama_msg = orchestrator._offline_response("xyzzy plugh")
    assert "Ollama" in ollama_msg
    assert "OPENAI_API_KEY for full" not in ollama_msg

    monkeypatch.setattr(settings, "AI_PROVIDER", "openai")
    cloud_msg = orchestrator._offline_response("xyzzy plugh")
    assert "OPENAI_API_KEY" in cloud_msg


def test_offline_knowledge_base_uses_word_boundaries(monkeypatch):
    orchestrator = make_orchestrator()
    monkeypatch.setattr(settings, "AI_PROVIDER", "openai")

    # "rain" contains "ai" — must NOT return the AI definition anymore.
    assert not orchestrator._offline_response("explain rain").startswith(
        "AI simulates"
    )
    assert orchestrator._offline_response("what is python").startswith(
        "Python is a high-level"
    )
    assert orchestrator._offline_response("tell me about javascript").startswith(
        "JavaScript powers"
    )


def test_wait_for_wake_word_delegates_to_service():
    orchestrator = make_orchestrator()
    expected = WakeResult(True, "what time is it", "transcript")
    orchestrator.wake_word_service = SimpleNamespace(
        wait=Mock(return_value=expected),
        is_available=True,
        backend_name="transcript",
        unavailable_reason="",
    )
    cont = lambda: True

    result = orchestrator.wait_for_wake_word(should_continue=cont, timeout_s=9)

    assert result is expected
    orchestrator.wake_word_service.wait.assert_called_once_with(
        should_continue=cont, timeout_s=9
    )
    assert orchestrator.wake_word_available is True
    assert orchestrator.wake_word_backend == "transcript"


def test_wait_for_wake_word_uses_settings_timeout_by_default(monkeypatch):
    orchestrator = make_orchestrator()
    orchestrator.wake_word_service = SimpleNamespace(
        wait=Mock(return_value=WakeResult(False)),
    )

    monkeypatch.setattr(settings, "WAKE_WORD_TIMEOUT", 7.0)
    orchestrator.wait_for_wake_word()
    assert orchestrator.wake_word_service.wait.call_args.kwargs["timeout_s"] == 7.0

    monkeypatch.setattr(settings, "WAKE_WORD_TIMEOUT", 0.0)
    orchestrator.wait_for_wake_word()
    assert orchestrator.wake_word_service.wait.call_args.kwargs["timeout_s"] is None


def test_wait_for_wake_word_without_service_reports_unavailable():
    orchestrator = make_orchestrator()  # __new__ — no wake service

    result = orchestrator.wait_for_wake_word()

    assert result.detected is False
    assert result.backend == "unavailable"
    assert orchestrator.wake_word_available is False
    assert orchestrator.wake_word_backend == "unavailable"
    assert "unavailable" in orchestrator.wake_word_unavailable_reason


def _orchestrator_with_wake(available):
    orchestrator = make_orchestrator()
    orchestrator._wake_word_enabled = False
    orchestrator.wake_word_service = SimpleNamespace(
        is_available=available,
        backend_name="transcript",
        unavailable_reason="no microphone" if not available else "",
    )
    return orchestrator


def test_set_wake_word_enabled_honest_on_and_off():
    orchestrator = _orchestrator_with_wake(True)

    assert orchestrator.set_wake_word_enabled(True) is True
    assert orchestrator._wake_word_enabled is True
    assert orchestrator.set_wake_word_enabled(False) is False
    assert orchestrator._wake_word_enabled is False


def test_set_wake_word_enabled_refuses_when_unavailable():
    orchestrator = _orchestrator_with_wake(False)

    assert orchestrator.set_wake_word_enabled(True) is False
    assert orchestrator._wake_word_enabled is False
    notes = [c.args for c in orchestrator.on_message.call_args_list]
    assert any("Wake word unavailable" in str(n) for n in notes)


def test_shutdown_disables_wake_word():
    orchestrator = make_orchestrator()
    orchestrator._wake_word_enabled = True
    orchestrator.tts.shutdown = Mock()

    orchestrator.shutdown()

    assert orchestrator._wake_word_enabled is False
    orchestrator.tts.shutdown.assert_called_once()


def test_get_status_reports_actual_subsystem_availability():
    orchestrator = make_orchestrator()
    orchestrator._ai_provider_status = "fallback"
    orchestrator.plugins.skills = {"system": object()}
    orchestrator.memory.get_stats = Mock(
        return_value={"total_messages": 5, "vector_memory": "offline"}
    )
    orchestrator.tts.is_available = False
    orchestrator.stt = SimpleNamespace(is_available=True)

    status = orchestrator.get_status()

    assert status == {
        "skills": ["system"],
        "memory": {"total_messages": 5, "vector_memory": "offline"},
        "ai": "fallback",
        "tts": "offline",
        "stt": "online",
        "wake_word": {
            "enabled": False,
            "available": False,
            "backend": "unavailable",
        },
    }
