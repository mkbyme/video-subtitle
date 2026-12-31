import re

import pytest
from fastapi.testclient import TestClient

from videosub import api, config, jobs, offline, srt, translator


class Fake:
    """Thay model thật: chép lại câu, viết hoa phần chữ thường để thấy là đã "dịch"."""

    def __init__(self, lang="zh"):
        self.lang, self.calls, self.reply = lang, [], lambda t: f"vi {t}"

    def size(self, text):
        return len(text) if self.lang == "zh" else len(text.split())

    def __call__(self, texts):
        self.calls.append(texts)
        return [self.reply(t) for t in texts]


@pytest.fixture
def model(monkeypatch):
    fake = Fake()

    def load(job, lang):
        fake.lang = lang
        return fake
    monkeypatch.setattr(offline, "_load", load)
    return fake


def run(texts, lang="zh", terms=(), job=None, target="vi", **kw):
    cues = [srt.Cue(i * 10, i * 1000, i * 1000 + 900, t) for i, t in enumerate(texts, 1)]
    cfg = {**config.DEFAULTS, "method": "offline", "source_lang": lang, "target_lang": target}
    return translator.translate(job or jobs.Job("t"), cues, cfg, "", list(terms), **kw)


def texts(r):
    return [c["text"] for c in r["cues"]]


def test_keeps_structure_tags_and_symbols(model):
    r = run(["你好", "", "<i>走吧</i>", "{\\an8}快<b>跑</b>！", "♪", "- 你是谁？\n- 我是张三"])
    assert [(c["index"], c["start"], c["end"]) for c in r["cues"]] == [(i * 10, i * 1000, i * 1000 + 900) for i in range(1, 7)]
    assert texts(r) == ["vi 你好", "", "<i>vi 走吧</i>", "{\\an8}vi 快跑！", "♪", "vi - 你是谁？\nvi - 我是张三"]
    assert not r["partial"] and not r["notes"]


def test_wrapped_sentence_is_joined_then_wrapped_again(model):
    r = run(["I really do not know what you are\ntalking about right now, my friend", "<i>He is\nhere</i>"], "en")
    assert model.calls[0] == ["I really do not know what you are talking about right now, my friend", "He is here"]
    rows = texts(r)[0].split("\n")
    assert len(rows) == 2 and abs(len(rows[0]) - len(rows[1])) < 15 and texts(r)[1] == "<i>vi He is here</i>"
    model.calls.clear()
    run(["我不知道\n你在说什么"])
    assert model.calls[0] == ["我不知道你在说什么"]


def test_english_is_sent_sentence_by_sentence(model):
    r = run(["Hello. How are you, Mr. Smith? I... I'm fine."], "en")
    assert model.calls[0] == ["Hello.", "How are you, Mr. Smith?", "I... I'm fine."]
    assert texts(r) == ["vi Hello. vi How are you, Mr. Smith? vi I... I'm fine."]


@pytest.mark.parametrize("text", ["他来了，我们走吧。" * 60, "字" * 700, "字QX" * 300])
def test_long_text_is_split_without_loss(text):
    parts = offline._fit(Fake(), text)
    assert "".join(parts) == text and all(len(p) <= offline.MAX_TOKENS for p in parts)
    assert not any(a[-1] == "Q" for a in parts)


TERMS = [("张三", "Trương Tam"), ("李世民", "Lý Thế Dân")]


def test_names_go_through_marks(model):
    r = run(["张三和李世民来了，张三！"], terms=TERMS)
    assert model.calls[0] == ["QX7和KX7来了，QX7！"]
    assert texts(r) == ["vi Trương Tam 和 Lý Thế Dân 来了，Trương Tam！"] and not r["notes"]


@pytest.mark.parametrize("bad", [lambda t: "mất", lambda t: t + t])
def test_broken_marks_fall_back_and_are_reported(model, bad):
    model.reply = lambda t: bad(t) if re.search(r"X\d", t) else f"vi {t}"
    r = run(["张三来了", "走吧"], terms=TERMS)
    assert texts(r) == ["vi 张三来了", "vi 走吧"]
    assert "câu 10." in r["notes"][0]


def test_lost_mark_is_retried_with_another(model):
    model.reply = lambda t: "mất" if "QX7" in t else f"vi {t}"
    r = run(["张三来了"], terms=TERMS)
    assert texts(r) == ["vi Trương Tam 来了"] and not r["notes"]


def test_many_names_in_one_cue_and_mark_in_source(model):
    chars = "甲乙丙丁戊己庚辛壬癸子丑寅卯辰巳午未申酉"
    r = run(["QX7" + chars], terms=[(c, f"Tên{i}.") for i, c in enumerate(chars)])
    assert texts(r)[0].startswith("vi QX7 Tên0.") and all(f"Tên{i}." in texts(r)[0] for i in range(20)) and not r["notes"]


def test_name_is_spaced_and_capitalized_at_sentence_start():
    back, g = {"QX7": "长老", "KX7": "师尊"}, {"长老": "trưởng lão", "师尊": "sư tôn"}
    assert offline._restore("QX7KX7 đi. QX7 và KX7", back, g) == "Trưởng lão sư tôn đi. Trưởng lão và sư tôn"
    assert offline._restore("- KX7... QX7đi", back, g) == "- Sư tôn... trưởng lão đi"


def test_cache_depends_on_direction_and_names(model):
    run(["你好张三"])
    model.calls.clear()
    assert texts(run(["你好张三"])) == ["vi 你好张三"] and not model.calls
    assert "Trương Tam" in texts(run(["你好张三"], terms=TERMS))[0] and model.calls
    model.calls.clear()
    run(["你好张三"], use_cache=False)
    assert model.calls


def test_cancel_keeps_finished_groups(model):
    job, cues = jobs.Job("t"), [f"第{i}句" for i in range(offline.GROUP * 3)]
    model.reply = lambda t: (job.cancel(), f"vi {t}")[1]
    with pytest.raises(jobs.Cancelled):
        run(cues, job=job)
    model.calls.clear()
    run(cues)
    assert sum(map(len, model.calls)) == offline.GROUP * 2
    assert not offline._run_lock.locked()


def test_empty_answer_keeps_source(model):
    model.reply = lambda t: "" if t == "走吧" else f"vi {t}"
    r = run(["你好", "走吧"])
    assert texts(r) == ["vi 你好", "走吧"] and r["partial"] and r["untranslated"] == [1]


@pytest.mark.parametrize("source,target", [("auto", "vi"), ("ja", "vi"), ("zh-hant", "vi"), ("zh", "en")])
def test_other_directions_are_refused(model, source, target):
    with pytest.raises(jobs.UserError, match="AI Offline chỉ dịch"):
        run(["你好"], source, target=target)


def test_wrong_language_is_warned(model):
    assert "không phải ngôn ngữ" in run(["你好"], "en")["notes"][0]
    assert "không phải ngôn ngữ" in run(["Hello"], "zh")["notes"][0]


def test_catalog_and_api(monkeypatch):
    for m in offline.MODELS.values():
        assert re.search(r"/resolve/[0-9a-f]{40}/", m["url"]) and {"model.bin", "config.json", "source.spm", "target.spm", "shared_vocabulary.json"} == set(m["files"])
        assert all(re.fullmatch(r"[0-9a-f]{64}", f["sha256"]) for f in m["files"].values())
    c = TestClient(api.app, base_url="http://localhost")
    assert [(m["lang"], m["ready"]) for m in c.get("/api/offline/models").json()["models"]] == [("zh", False), ("en", False)]
    asked = []
    monkeypatch.setattr(offline, "prepare", lambda job, lang: asked.append(lang))
    job = jobs.get(c.post("/api/offline/download", json={"lang": "en"}).json()["job"])
    while job.status == "running":
        pass
    assert asked == ["en"] and c.post("/api/offline/download", json={"lang": "ja"}).status_code == 422
    s = {k: v for k, v in c.get("/api/settings").json().items() if k in config.DEFAULTS}
    assert c.put("/api/settings", json={**s, "method": "offline"}).json()["method"] == "offline"
