"""Streaming speech: each finished sentence is spoken while the model is still writing the next one."""

from __future__ import annotations

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage

from veda.agent.assistant import Assistant, Reply, Session
from veda.agent.graph import LlmAgent
from veda.agent.registry import Registry
from veda.agent.stream import SentenceSplitter, whole_sentences
from veda.voice.pipeline import VoicePipeline

# ---- the splitter -----------------------------------------------------------------------------------------------


def feed_all(pieces, **kw):
    sp, out = SentenceSplitter(**kw), []
    for piece in pieces:
        out += sp.feed(piece)
    return out, sp.flush()


def test_sentences_come_out_as_soon_as_they_are_complete():
    out, tail = feed_all(["Hello the", "re, my friend. How are", " you doing today? I'm", " glad you asked!"])
    assert out == ["Hello there, my friend.", "How are you doing today?"] and tail == "I'm glad you asked!"


def test_abbreviations_decimals_and_short_fragments_do_not_split():
    out, tail = feed_all(["Dr. Rao said the disk is 3.5 GB full. Mr. Sharma agrees with him. Okay. ",
                          "That is all for now."])
    assert out == ["Dr. Rao said the disk is 3.5 GB full.", "Mr. Sharma agrees with him."]
    assert tail == "Okay. That is all for now."  # "Okay." was too short to stand alone: it joins the next one
    assert feed_all(["Hi. "])[0] == []


def test_a_dangling_half_sentence_is_never_spoken():
    out, tail = feed_all(["First sentence is whole. And then the model ran out of ro"])
    assert out == ["First sentence is whole."] and tail == ""
    assert whole_sentences("One whole sentence. And a half") == "One whole sentence."
    assert whole_sentences("All done here.") == "All done here." and whole_sentences("half only") == "half only"
    assert whole_sentences("") == ""


# ---- the agent ---------------------------------------------------------------------------------------------------


class Chat(GenericFakeChatModel):
    def bind_tools(self, tools, **kw):
        return self


def agent(cfg, safety, text):
    return LlmAgent(cfg, Registry(cfg, safety, junk_env={}), model=Chat(messages=iter([AIMessage(content=text)])))


def test_agent_streams_conversation_sentence_by_sentence(cfg, safety):
    got = []
    out = agent(cfg, safety, "Haha, you're kind. I try to keep things light. What's next on your list?").run(
        "you're funny", on_sentence=got.append)
    assert got == ["Haha, you're kind.", "I try to keep things light.", "What's next on your list?"]
    assert out == " ".join(got)
    assert agent(cfg, safety, "x").is_chat("you're funny") and not agent(cfg, safety, "x").is_chat("why is my pc slow")


def test_agent_drops_the_cut_off_end_in_both_paths(cfg, safety):
    got = []
    text = "That sounds hard, and I get it. Try one small step first, then see how you feel about the rest of th"
    assert agent(cfg, safety, text).run("I feel low", on_sentence=got.append) == "That sounds hard, and I get it."
    assert got == ["That sounds hard, and I get it."]
    assert agent(cfg, safety, text).run("I feel low") == "That sounds hard, and I get it."  # not streamed: trimmed too


def test_tool_questions_never_stream(cfg, safety):
    got = []
    model = Chat(messages=iter([AIMessage(content="", tool_calls=[{"name": "find_junk", "args": {}, "id": "c"}]),
                                AIMessage(content="You have no junk, which is rare.")]))
    out = LlmAgent(cfg, Registry(cfg, safety, junk_env={}), model=model).run("is there anything to tidy up?",
                                                                           on_sentence=got.append)
    assert out == "You have no junk, which is rare." and got == []


# ---- the assistant and the voice pipeline -----------------------------------------------------------------------


class StreamingLlm:
    def __init__(self, chat=True):
        self.chat, self.calls = chat, []

    def is_chat(self, text):
        return self.chat

    def run(self, text, history=None, on_sentence=None):
        self.calls.append(on_sentence is not None)
        if on_sentence:
            for s in ("Sure, happy to chat.", "What would you like to talk about?"):
                on_sentence(s)
        return "Sure, happy to chat. What would you like to talk about?"


class PlainLlm:
    """An older language-model object with no streaming support."""

    def run(self, text, history=None):
        return "plain answer"


def test_assistant_reports_what_was_streamed(cfg, safety):
    reg = Registry(cfg, safety, junk_env={})
    llm = StreamingLlm()
    a = Assistant(cfg, safety, reg, llm=llm)
    heard = []
    r = a.handle("let us talk philosophy for a bit", Session(), on_sentence=heard.append)
    assert r.intent == "llm" and r.streamed == heard == ["Sure, happy to chat.", "What would you like to talk about?"]
    assert llm.calls == [True]
    assert a.handle("let us talk philosophy for a bit", Session()).streamed == [] and llm.calls == [True, False]
    plain = Assistant(cfg, safety, reg, llm=PlainLlm())
    assert plain.handle("hmm tell me more", Session(), on_sentence=heard.append).text == "plain answer"
    other = Assistant(cfg, safety, reg, llm=StreamingLlm(chat=False))
    assert other.handle("hmm tell me more", Session(), on_sentence=heard.append).streamed == []


class Speaker:
    def __init__(self):
        self.said = []

    def speak(self, text, lang):
        self.said.append((text, lang))

    def release_idle(self, idle):
        pass


class Tr:
    def translate(self, text, src, tgt):
        return text if src == tgt else f"[{tgt}] {text}"

    def release_idle(self, idle):
        pass


def pipe(cfg, safety, llm, **opts):
    cfg["voice"].update(opts)
    a = Assistant(cfg, safety, Registry(cfg, safety, junk_env={}), llm=llm)
    sp = Speaker()
    return VoicePipeline(cfg, a, stt=None, translator=Tr(), speaker=sp, player=None, vad=lambda x: x,
                         denoiser=lambda x: x), sp


def test_voice_speaks_each_sentence_as_it_arrives_and_not_twice(cfg, safety):
    p, sp = pipe(cfg, safety, StreamingLlm())
    turn = p.respond("let us talk philosophy for a bit", "en", Session())
    assert [t for t, _ in sp.said] == ["Sure, happy to chat.", "What would you like to talk about?"]  # no filler
    assert turn.spoken == "Sure, happy to chat. What would you like to talk about?"
    assert turn.timings["to_first_audio"] <= turn.timings["assistant"] + 0.01  # speaking began before it finished


def test_filler_is_for_the_slow_path_only_and_other_languages_do_not_stream(cfg, safety):
    p, sp = pipe(cfg, safety, StreamingLlm(chat=False))
    p.respond("let us talk philosophy for a bit", "en", Session())
    assert len(sp.said) == 2 and sp.said[0][0] == "One moment, sir."  # the filler, then the whole reply
    p2, sp2 = pipe(cfg, safety, StreamingLlm())
    p2.respond("let us talk philosophy for a bit", "te", Session())
    assert sp2.said[-1][1] == "te" and sp2.said[-1][0].startswith("[te]")  # translated as one piece, not streamed
    p3, sp3 = pipe(cfg, safety, StreamingLlm(), stream_speech=False)
    p3.respond("let us talk philosophy for a bit", "en", Session())
    assert len(sp3.said) == 2  # old behaviour: a filler, then the whole reply in one piece


def test_rule_answers_and_the_spoken_length_limit(cfg, safety):
    p, sp = pipe(cfg, safety, StreamingLlm())
    p.respond("tell me a joke", "en", Session())
    assert len(sp.said) == 1  # answered by a rule: spoken once, as before

    class Long(StreamingLlm):
        def run(self, text, history=None, on_sentence=None):
            for i in range(30):
                on_sentence(f"This is sentence number {i} and it keeps going on.")
            return "x"

    p2, sp2 = pipe(cfg, safety, Long(), max_spoken_chars=100)
    p2.respond("let us talk philosophy for a bit", "en", Session())
    assert 3 <= len(sp2.said) <= 6  # stops reading once about twice the spoken limit is reached


def test_reply_default_has_no_streamed_sentences():
    assert Reply("x").streamed == []
