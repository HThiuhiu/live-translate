"""Test các khâu không cần thiết bị âm thanh / mạng / model."""
import threading
import time

import numpy as np

from live_translate.asr.recognizer import tokens_to_words
from live_translate.asr.streamer import StreamingTranscriber, agree
from live_translate.asr.vad import FRAME, SR, EnergyVad
from live_translate.audio.mixer import Fifo, Mixer
from live_translate.audio.stretch import SilenceTrimmer, Wsola
from live_translate.config import AsrCfg, ChunkCfg, VadCfg
from live_translate.text.chunker import Chunker
from live_translate.types import Word


# ------------------------------------------------------------------ recognizer
def test_tokens_to_words_groups_pieces_and_punct():
    toks = [" G", "ood", " m", "or", "ning", ",", " every", "one", "."]
    ts = [0.0, 0.24, 0.4, 0.48, 0.56, 0.72, 0.8, 1.04, 1.2]
    ws = tokens_to_words(toks, ts, 2.0)
    assert [w.text for w in ws] == ["Good", "morning,", "everyone."]
    assert ws[0].start == 0.0 and ws[0].end <= ws[1].start
    assert ws[-1].end <= 2.0


# ------------------------------------------------------------------ fifo / mixer
def test_fifo_pull_and_drop():
    f = Fifo()
    f.push(np.arange(5, dtype=np.float32))
    f.push(np.arange(5, 10, dtype=np.float32))
    out, n = f.pull(7)
    assert n == 7 and list(out) == [0, 1, 2, 3, 4, 5, 6]
    f.drop(2)
    out, n = f.pull(5)
    assert n == 1 and out[0] == 9 and f.n == 0


def test_mixer_ducks_original_while_translation_plays():
    sr = 48000
    m = Mixer(sr, 2, original_volume=0.5, duck=0.2, tts_volume=1.0)
    for _ in range(40):
        m.push_orig(np.ones((480, 2), np.float32))
        m.render(480)
    quiet = float(np.abs(m.render(480)).mean())
    assert abs(quiet - 0.5) < 0.05                      # chỉ tiếng gốc ở mức original_volume
    m.push_tts(np.full(sr, 0.002, np.float32))          # bản dịch (rất nhỏ) đang phát -> tiếng gốc bị hạ
    for _ in range(40):
        m.push_orig(np.ones((480, 2), np.float32))
        out = m.render(480)
    assert abs(float(np.abs(out).mean()) - 0.5 * 0.2) < 0.03


def test_mixer_waiting_silence_does_not_duck_original():
    """Khớp hình: khoảng lặng chèn để chờ tới giờ hẹn không được hạ tiếng gốc."""
    m = Mixer(48000, 2, original_volume=0.5, duck=0.2)
    m.push_tts(np.zeros(48000, np.float32))
    for _ in range(60):
        m.push_orig(np.ones((480, 2), np.float32))
        out = m.render(480)
    assert abs(float(np.abs(out).mean()) - 0.5) < 0.05


def test_mixer_delay_holds_original_back():
    """Khớp hình: tiếng gốc ra muộn đúng số giây đã đặt; bỏ đặt thì nghe lại ngay, không dồn."""
    sr = 48000
    m = Mixer(sr, 2, original_volume=1.0, duck=1.0)
    m.set_delay(1.0)
    first = None
    for i in range(200):                                   # 200 block 10 ms = 2 giây
        m.push_orig(np.full((480, 2), 0.5, np.float32))
        loud = float(np.abs(m.render(480)).max()) > 0.1
        if first is None and loud:
            first = i * 0.01
    assert first is not None and 1.0 <= first <= 1.12      # 1 giây + đệm 60 ms
    assert abs(m.orig.n / sr - 1.06) < 0.05                # đệm đứng yên quanh mức đích, không phình
    m.set_delay(0.0)
    assert m.orig.n / sr < 0.1
    m.push_orig(np.full((480, 2), 0.5, np.float32))
    assert float(np.abs(m.render(480)).max()) > 0.1


def test_mixer_bypass_plays_original_full_and_never_clips():
    m = Mixer(48000, 2, original_volume=0.1, duck=0.3)
    m.translate_on = False
    for _ in range(60):
        m.push_orig(np.full((480, 2), 0.8, np.float32))
        out = m.render(480)
    assert abs(float(out.mean()) - 0.8) < 0.05
    m.push_tts(np.full(4800, 0.9, np.float32))
    assert float(np.abs(m.render(480)).max()) <= 1.0


def test_mixer_trims_when_capture_runs_ahead():
    m = Mixer(48000, 2)
    for _ in range(100):                                 # đẩy 2 giây mà không ai kéo
        m.push_orig(np.zeros((960, 2), np.float32))
    assert m.orig.n <= int(Mixer.OVERFLOW * 48000) + 960 and m.trims > 0


# ------------------------------------------------------------------ stretch
def test_wsola_shortens_by_speed_and_keeps_level():
    sr = 48000
    t = np.arange(sr * 2) / sr
    x = (0.5 * np.sin(2 * np.pi * 180 * t)).astype(np.float32)
    w = Wsola(sr, 1.25)
    out = np.concatenate([w.process(x[i:i + 4800]) for i in range(0, len(x), 4800)] + [w.flush()])
    assert abs(len(out) / len(x) - 1 / 1.25) < 0.04
    mid = out[sr // 4: sr]
    assert 0.3 < float(np.sqrt(np.mean(mid ** 2))) / (0.5 / np.sqrt(2)) < 1.2
    assert float(np.abs(np.diff(mid)).max()) < 0.1       # không có bước nhảy (tiếng tách)


def test_silence_trimmer_cuts_lead_and_caps_tail():
    sr = 48000
    x = np.concatenate([np.zeros(sr // 5), np.full(sr // 2, 0.3), np.zeros(sr // 2)]).astype(np.float32)
    tr = SilenceTrimmer(sr)
    out = np.concatenate([tr.process(x[i:i + 2400]) for i in range(0, len(x), 2400)] + [tr.flush()])
    assert len(out) < sr // 2 + int(0.13 * sr)
    assert abs(float(out[sr // 50])) > 0.2               # tiếng bắt đầu gần như ngay


# ------------------------------------------------------------------ chunker
def _words(text, t0=0.0, dt=0.3):
    return [Word(w, t0 + i * dt, t0 + i * dt + 0.25) for i, w in enumerate(text.split())]


def _chunker(**kw):
    out = []
    now = [100.0]
    c = Chunker(ChunkCfg(**kw), out.append, clock=lambda: now[0])
    return c, out, now


def test_chunker_flushes_at_sentence_end():
    c, out, _ = _chunker()
    c.on_words(_words("Hello there. And then we"), False, 100.0)
    assert [u.text for u in out] == ["Hello there."]
    assert len(c.pending) == 3


def test_chunker_flushes_at_comma_only_when_long_enough():
    c, out, _ = _chunker(clause_words=5)
    c.on_words(_words("Well, I think"), False, 100.0)
    assert out == []
    c.on_words(_words("that this is fine, and"), False, 100.0)
    assert [u.text for u in out] == ["Well, I think that this is fine,"]


def test_chunker_final_flushes_everything_and_holds_tiny_fragment():
    c, out, now = _chunker(min_words=3, hold=0.8)
    c.on_words(_words("So we"), True, 100.0)
    assert out == []                                      # 2 từ: chờ gộp
    now[0] += 1.0
    c.tick()
    assert [u.text for u in out] == ["So we"] and out[0].final
    c.on_words(_words("this is the end"), True, 100.0)
    assert out[-1].text == "this is the end"


def test_chunker_skips_fillers_and_respects_abbreviations():
    c, out, _ = _chunker()
    c.on_words(_words("Uh, um."), True, 100.0)
    assert out == []
    c.on_words(_words("Dr. Smith is here."), False, 100.0)
    assert [u.text for u in out] == ["Dr. Smith is here."]


def test_chunker_overdue_cuts_before_joiner():
    c, out, now = _chunker(max_wait=2.0)
    c.on_words(_words("we are going to talk about how neural networks learn"), False, 100.0)
    now[0] = 100.0 + 2.5
    c.tick()
    assert [u.text for u in out] == ["we are going to talk about"]
    assert c.pending[0][0].text == "how"


def test_chunker_joins_sentence_split_by_a_pause():
    """Người nói ngừng giữa câu, model đặt dấu chấm ("have borne." rồi "that out."): gộp lại và bỏ dấu chấm đó."""
    c, out, now = _chunker(hold=0.9)
    c.on_words(_words("have borne."), True, 100.0)
    assert out == []                                      # câu 2 từ ở chỗ ngừng: chờ xem có phần sau không
    now[0] += 0.6
    c.on_words(_words("that out.", t0=1.0), True, 100.0)
    assert [u.text for u in out] == ["have borne that out."]
    c.on_words(_words("So let me. give you a sense.", t0=3.0), False, 100.0)
    assert out[-1].text == "So let me give you a sense."   # chữ viết thường sau dấu chấm: vẫn là 1 câu


def test_chunker_short_reply_is_read_at_once_and_new_sentence_splits():
    c, out, now = _chunker()
    c.on_words(_words("Okay."), True, 100.0)
    assert [u.text for u in out] == ["Okay."]
    c.on_words(_words("Thank you. So today we", t0=1.0), False, 100.0)
    assert out[-1].text == "Thank you."                   # ngay sau là câu mới viết hoa: cắt như cũ


def test_chunker_lone_joiner_waits_for_the_rest_or_is_dropped():
    c, out, now = _chunker(hold=0.9, max_wait=2.0)
    c.on_words(_words("or,"), True, 100.0)
    now[0] += 1.0
    c.tick()
    assert out == [] and len(c.pending) == 1              # hết hold mà chỉ có "or,": chưa đọc
    c.on_words(_words("we could just stop here.", t0=1.5), True, 100.0)
    assert [u.text for u in out] == ["or, we could just stop here."]
    c.on_words(_words("and", t0=5.0), True, 100.0)
    now[0] = 100.0 + 5.0 + 10.0
    c.tick()
    assert len(out) == 1 and c.pending == []               # "and" đứng một mình mãi: bỏ, không đọc "và"


def test_chunker_waits_when_speaker_pauses_mid_phrase():
    """Ngừng lấy hơi khi câu còn dở ("... in some regards to"): chờ nối với phần sau, không đọc nửa câu."""
    c, out, now = _chunker(hold=0.9, hold_open=1.4)
    c.on_words(_words("but it is very similar in some regards to"), True, 100.0)
    now[0] += 1.0
    c.tick()
    assert out == []
    c.on_words(_words("what people use for space propulsion.", t0=4.0), True, 100.0)
    assert [u.text for u in out] == ["but it is very similar in some regards to what people use for space propulsion."]
    c.on_words(_words("this drone is powered by", t0=9.0), True, 100.0)
    now[0] += 1.5
    c.tick()
    assert out[-1].text == "this drone is powered by"   # không ai nói tiếp: hết hạn chờ thì vẫn đọc


def test_chunker_drops_tag_question_left_from_previous_sentence():
    c, out, _ = _chunker()
    c.on_words(_words("right? So, not only do you need efficiency, but"), False, 100.0)
    assert out[0].text == "So, not only do you need efficiency,"


def test_chunker_forced_cut_does_not_end_on_the_or_of():
    c, out, now = _chunker(max_wait=2.0)                  # hạn ép = 3.0 s
    c.on_words(_words("energy tends to flow through a"), False, 100.0)
    now[0] = 100.0 + 3.2
    c.tick()
    assert out == []                                      # dở cụm ("... a"): chờ thêm chút
    now[0] = 100.0 + 3.7
    c.tick()
    assert [u.text for u in out] == ["energy tends to flow"]
    assert [w.text for w, _ in c.pending] == ["through", "a"]


# ------------------------------------------------------------------ streaming transcriber
class FakeRec:
    """Giả lập model: mỗi từ là 1 đoạn 0.4 s có biên độ riêng (0.05 + k/200) -> đọc lại được từ thứ k.
    Từ bị cắt còn dưới 0.25 s (do đệm bị cắt đầu / đang nói dở) thì coi như chưa nghe ra."""

    def transcribe(self, x, pos=None, pad_end=0.0):
        k = np.rint((np.abs(x) - 0.05) * 200).astype(int)
        k[np.abs(x) < 0.04] = 0
        edges = np.flatnonzero(np.diff(k)) + 1
        out = []
        for s, e in zip(np.r_[0, edges], np.r_[edges, len(k)]):
            if k[s] > 0 and (e - s) >= 0.25 * SR:
                out.append(Word(name(int(k[s])), s / SR, e / SR))
        return out


def name(k):
    """Tên từ không chứa chữ số (bộ nhận giọng thật giữ lại số ở đuôi câu, test này không đo việc đó)."""
    return "w" + "".join("abcdefghij"[int(c)] for c in str(k))


def _speech(n_words, first=1):
    step = int(0.4 * SR)
    return np.concatenate([np.full(step, 0.05 + (first + i) / 200, np.float32) for i in range(n_words)])


def _run_stream(audio, **asr_kw):
    got = []
    st = StreamingTranscriber(FakeRec(), EnergyVad(-60), VadCfg(end_silence=0.35),
                              AsrCfg(decode_interval=0.4, **asr_kw),
                              lambda ws, final, off, *more: (ws or final) and got.append(([w.text for w in ws], final)))
    for i in range(0, len(audio), FRAME):
        st.feed(audio[i:i + FRAME])
        # chạy đồng bộ thay cho thread giải mã
        while True:
            with st._lock:
                if st._finals:
                    job = (st._finals.popleft(), True)
                elif st._want_partial and st._cur is not None:
                    job = (st._cur, False)
                else:
                    job = None
                st._want_partial = False
            if job is None:
                break
            st._decode(*job)
    return got


def test_agree_ignores_case_and_punctuation():
    a = [Word("Hello,", 0, 1), Word("world", 1, 2)]
    b = [Word("hello", 0, 1), Word("World.", 1, 2), Word("x", 2, 3)]
    assert agree(a, b) == 2


def test_stream_commits_words_before_the_sentence_ends():
    audio = np.concatenate([np.zeros(SR // 2, np.float32), _speech(12), np.zeros(SR, np.float32)])
    got = _run_stream(audio)
    words = [w for ws, _ in got for w in ws]
    assert words == [name(k) for k in range(1, 13)]          # đủ, đúng thứ tự, không lặp
    first_final = next(i for i, (_, f) in enumerate(got) if f)
    early = [w for ws, f in got[:first_final] for w in ws]
    assert len(early) >= 6                                    # phần lớn được chốt khi còn đang nói
    assert got[-1][1] is True


def test_stream_two_utterances_and_silence_gives_nothing():
    gap = np.zeros(SR, np.float32)
    audio = np.concatenate([gap, _speech(3), gap, _speech(4, first=10), gap])
    got = _run_stream(audio)
    words = [w for ws, _ in got for w in ws]
    assert words == [name(k) for k in (1, 2, 3, 10, 11, 12, 13)]
    assert sum(1 for _, f in got if f) == 2
    assert _run_stream(np.zeros(SR * 3, np.float32)) == []


def test_stream_buffer_stays_bounded_on_long_speech():
    audio = np.concatenate([np.zeros(SR // 2, np.float32), _speech(60), np.zeros(SR, np.float32)])
    seen = []

    class Rec(FakeRec):
        def transcribe(self, x, pos=None, pad_end=0.0):
            seen.append(len(x) / SR)
            return super().transcribe(x)

    got = []
    st = StreamingTranscriber(Rec(), EnergyVad(-60), VadCfg(), AsrCfg(decode_interval=0.4, context_keep=1.5),
                              lambda ws, final, off, *more: got.append(ws))
    for i in range(0, len(audio), FRAME):
        st.feed(audio[i:i + FRAME])
        while True:
            with st._lock:
                job = (st._finals.popleft(), True) if st._finals else \
                      ((st._cur, False) if st._want_partial and st._cur is not None else None)
                st._want_partial = False
            if job is None:
                break
            st._decode(*job)
    assert max(seen) < 6.0                                    # 24 giây nói nhưng đệm giải mã luôn ngắn
    assert len([w for ws in got for w in ws]) == 60


# ------------------------------------------------------------------ nhìn trước, giọng theo người nói, tốc độ, hẹn giờ
def test_chunker_cuts_at_joiner_seen_in_preview():
    """Từ nối và 2 từ sau nó mới chỉ được model thấy (chưa chốt) là đủ để cắt: sớm hơn ~0.5 s."""
    c, out, _ = _chunker()
    c.on_words(_words("we are going to talk about"), False, 100.0)
    assert out == []
    c.on_words([], False, 100.0, _words("how neural"))
    assert out == []                                       # mới thấy 1 từ sau từ nối: chưa chắc
    c.on_words([], False, 100.0, _words("how neural networks"))
    assert [u.text for u in out] == ["we are going to talk about"]
    c.on_words(_words("how neural networks learn."), True, 100.0)
    assert [u.text for u in out][-1] == "how neural networks learn."


def test_chunker_late_punctuation_flushes_clause():
    """Từ được chốt là "day"; lần giải mã sau model viết "day," -> mẩu được đẩy đi ngay, không chờ hết hạn."""
    c, out, _ = _chunker()
    c.on_words(_words("From that period to the present day"), False, 100.0)
    assert out == []
    c.on_words([], False, 100.0, _words("I have"), "day,")
    assert [u.text for u in out] == ["From that period to the present day,"]


def test_chunker_waits_for_punctuation_that_is_about_to_arrive():
    """Quá hạn nhưng dấu câu sắp tới trong 1 từ nữa: chờ nó thay vì cắt giữa cụm ("same general | conclusions")."""
    c, out, now = _chunker(max_wait=2.0)
    c.on_words(_words("has arrived at almost exactly the same general"), False, 100.0, _words("conclusions. that"))
    now[0] = 100.0 + 3.2                                   # quá 1.5 lần hạn
    c.tick()
    assert out == []
    c.on_words(_words("conclusions."), False, 100.0)
    assert [u.text for u in out] == ["has arrived at almost exactly the same general conclusions."]


def _tone(hz, seconds):
    """Giọng giả: cơ bản + 2 hoạ âm."""
    t = np.arange(int(SR * seconds)) / SR
    return (0.3 * np.sin(2 * np.pi * hz * t) + 0.2 * np.sin(4 * np.pi * hz * t)
            + 0.1 * np.sin(6 * np.pi * hz * t)).astype(np.float32)


def _tracked(audio):
    from live_translate.asr.pitch import PitchTracker
    tr = PitchTracker(SR)
    for i in range(0, len(audio), 320):
        tr.feed(audio[i:i + 320], (i + 320) / SR)
    return tr


def test_voice_follows_speaker_pitch():
    from live_translate.asr.pitch import VoicePicker
    tr = _tracked(np.concatenate([_tone(115, 3.0), _tone(220, 6.0)]))      # nam nói 3 s, rồi nữ nói 6 s
    pick = VoicePicker(tr, "nam", "nữ", "nữ")
    v, f0 = pick.pick(0.5, 2.5)
    assert v == "nam" and abs(f0 - 115) < 6
    assert pick.pick(3.2, 4.0)[0] == "nam"                 # nữ mới nói 1 giây: chưa đủ để đổi
    v, f0 = pick.pick(7.0, 8.5)
    assert v == "nữ" and abs(f0 - 220) < 10                # nữ nói được vài giây: giọng đọc đổi theo
    assert pick.pick(20.0, 21.0)[0] == "nữ"                # không có tiếng: giữ nguyên


def test_voice_stays_put_for_a_borderline_speaker():
    """Người nói có cao độ lưng chừng, lên xuống theo từng mẩu: giọng đọc không được đổi qua đổi lại."""
    from live_translate.asr.pitch import VoicePicker
    rng = np.random.default_rng(3)
    tr = _tracked(np.concatenate([_tone(float(f), 0.4) for f in rng.uniform(125, 195, 30)]))    # 12 s, trung vị ~160 Hz
    pick = VoicePicker(tr, "nam", "nữ", "nữ")
    assert len({pick.pick(t, t + 1.5)[0] for t in np.arange(0.5, 10.5, 1.0)}) == 1          # chọn 1 lần rồi giữ


class _Tts:
    sr = 48000

    def __init__(self):
        self.calls = []

    def stream(self, text, voice=None):
        self.calls.append((text, voice))
        t = np.arange(int(self.sr * 0.2 * len(text.split()))) / self.sr     # 5 âm tiết / giây
        yield (0.2 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)


def _pipe(clock, **tts_kw):
    from live_translate.config import Config
    from live_translate.metrics import Metrics
    from live_translate.pipeline import Pipeline
    cfg = Config()
    for k, v in tts_kw.items():
        setattr(cfg.tts, k, v)
    mixer = Mixer(48000, 2)
    tts = _Tts()
    return Pipeline(cfg, mixer, FakeRec(), EnergyVad(-60), lambda t: (t, "x"), tts, Metrics(None), clock=clock), tts


def test_speed_is_natural_unless_translation_is_longer_than_source():
    from live_translate.types import Unit
    p, _ = _pipe(time.time)
    short = Unit(1, "a b c d e f", 100.0, 102.0, 102.4, False, vi="một hai ba bốn năm")              # 1.0 s đọc / 2.0 s gốc
    long = Unit(2, "a b c", 100.0, 101.0, 101.4, False, vi="một hai ba bốn năm sáu bảy tám chín mười")  # 2.0 s đọc / 1.0 s gốc
    assert p._speed_for(short, 0.0) == p.cfg.tts.base_speed            # ngắn hơn câu gốc: tốc độ nền
    assert p._speed_for(long, 0.0) == p.cfg.tts.max_speed              # dài gấp đôi câu gốc: nhanh hết mức
    assert p.cfg.tts.base_speed < p._speed_for(short, 1.0) < p.cfg.tts.max_speed     # đang trễ 1 giây: nhanh thêm
    assert p._speed_for(short, 0.3) == p.cfg.tts.base_speed            # chỉ dồn 0.3 s: cứ đọc nối tiếp, chưa vội
    p.sync_delay = 4.0
    assert p._speed_for(short, 0.0) == 1.0                             # khớp hình: đọc đúng tự nhiên, không nén
    assert p._speed_for(short, 0.3) > 1.0                              # khớp hình trễ giờ hẹn 0.3 s: đuổi ngay
    p.sync_delay = 0.0
    p._prev_speed = p.cfg.tts.base_speed                   # mẩu trước đọc tốc độ thường, mẩu này nối liền ngay sau
    s = p._speed_for(long, 0.0, contiguous=True)
    assert abs(s - (p.cfg.tts.base_speed + p.cfg.tts.speed_step)) < 1e-9     # chỉ nhanh lên từng bước, không giật
    assert p._speed_for(long, 0.0, contiguous=False) == p.cfg.tts.max_speed  # có quãng lặng ở giữa: đổi thẳng
    p._learn_rate(long, 10 / 4.0)                          # giọng này thật ra đọc 4 âm tiết / giây
    assert p.rate[""] == 4.0


def test_sync_mode_plays_each_unit_at_its_slot():
    """Khớp hình: mẩu xong sớm thì chờ tới đúng giờ hẹn (lúc câu gốc bắt đầu + độ trễ); mẩu không kịp thì phát ngay."""
    from live_translate.types import Unit
    now = [1000.0]
    p, tts = _pipe(lambda: now[0], voice="Mai Anh")
    p.set_sync(3.0)
    assert abs(p.mixer.delay - (3.0 - 0.06 - 0.03)) < 1e-6          # tiếng gốc giữ trễ theo
    th = threading.Thread(target=p._speak, daemon=True)
    th.start()
    on_time = Unit(1, "hello there my friend", 998.5, 999.6, 999.9, False, vi="xin chào bạn tôi")
    late = Unit(2, "and this one is late", 995.0, 996.0, 999.9, False, vi="còn mẩu này bị trễ")
    p.tts_q.put(on_time)
    p.tts_q.put(late)
    time.sleep(0.6)
    p._stop.set()
    th.join(1)
    assert abs(on_time.t_play - (998.5 + 3.0)) < 0.02               # đúng giờ hẹn
    assert abs(p.mixer.tts.n / 48000 - (1.5 + 0.8 + 0.8)) < 0.4     # 1.5 s lặng chờ + 2 mẩu
    assert late.slot == 998.0 and abs(late.t_play - (on_time.t_play + 0.8)) < 0.2   # không kịp giờ: phát ngay sau mẩu trước
    assert late.speed >= 1.0 + p.cfg.tts.speed_step - 1e-9          # và đọc nhanh lên để đuổi (từng bước, không giật)
    assert tts.calls[0][1] == "Mai Anh"


def test_pipeline_is_not_idle_while_last_clause_is_being_read():
    """Bộ đọc đang lấy tiếng của mẩu cuối (chưa đưa gì vào Mixer): chưa được coi là xong việc."""
    p, _ = _pipe(time.time)
    assert p.idle()
    p._tts_busy = True
    assert not p.idle()


def test_filler_is_dropped_only_when_behind():
    from live_translate.pipeline import is_discourse
    assert is_discourse("Okay.") and is_discourse("All right, so") and is_discourse("You know,")
    assert not is_discourse("Okay, let's start.") and not is_discourse("No.") and not is_discourse("First.")


# ------------------------------------------------------------------ nhận giọng: ngữ cảnh thật, ra rỗng, gửi theo phiên
def _drive(st, audio):
    """Chạy bộ chốt chữ đồng bộ (thay cho thread giải mã)."""
    for i in range(0, len(audio), FRAME):
        st.feed(audio[i:i + FRAME])
        while True:
            with st._lock:
                job = (st._finals.popleft(), True) if st._finals else \
                      ((st._cur, False) if st._want_partial and st._cur is not None else None)
                st._want_partial = False
            if job is None:
                break
            st._decode(*job)


def test_stream_decodes_with_real_context_and_no_repeats_across_sentences():
    """Đệm của câu sau chứa cả đuôi câu trước (ngữ cảnh thật 5 s): model thấy lại từ cũ nhưng không từ nào bị lặp."""
    lens = []

    class Rec(FakeRec):
        def transcribe(self, x, pos=None, pad_end=0.0):
            lens.append(len(x) / SR)
            return super().transcribe(x)

    got = []
    st = StreamingTranscriber(Rec(), EnergyVad(-60), VadCfg(end_silence=0.35), AsrCfg(decode_interval=0.4),
                              lambda ws, final, off, *more: got.extend(w.text for w in ws))
    pause = np.zeros(int(0.5 * SR), np.float32)
    _drive(st, np.concatenate([pause, _speech(4), pause, _speech(4, first=10), pause, _speech(3, first=20), pause * 3]))
    assert got == [name(k) for k in (1, 2, 3, 4, 10, 11, 12, 13, 20, 21, 22)]
    assert min(lens) >= 4.9                                   # không lần giải mã nào thiếu ngữ cảnh


def test_stream_retries_when_model_returns_nothing():
    """Model trả rỗng dù đang có tiếng nói (Parakeet hay bị với đệm ngắn): thử lại kèm lặng ở cuối là ra chữ."""
    class Rec(FakeRec):
        def transcribe(self, x, pos=None, pad_end=0.0):
            return super().transcribe(x) if pad_end else []

    got = []
    st = StreamingTranscriber(Rec(), EnergyVad(-60), VadCfg(end_silence=0.35), AsrCfg(decode_interval=0.4),
                              lambda ws, final, off, *more: got.extend(w.text for w in ws))
    _drive(st, np.concatenate([np.zeros(SR // 2, np.float32), _speech(8), np.zeros(SR, np.float32)]))
    assert got == [name(k) for k in range(1, 9)]
    assert st.retries >= 3


def test_stream_close_does_not_trust_an_empty_guess():
    """Lần giải mã đón đầu ra rỗng mà rõ ràng có tiếng nói: lúc đóng câu phải giải mã lại, không được coi là hết chữ."""
    class Rec(FakeRec):
        def transcribe(self, x, pos=None, pad_end=0.0):
            quiet_tail = float(np.abs(x[-int(0.3 * SR):]).max()) < 0.01       # chỉ ra chữ khi cuối đệm đã lặng hẳn 0.3 s
            return super().transcribe(x) if quiet_tail else []

    got = []
    st = StreamingTranscriber(Rec(), EnergyVad(-60), VadCfg(end_silence=0.35), AsrCfg(decode_interval=0.4),
                              lambda ws, final, off, *more: got.append(([w.text for w in ws], final)))
    _drive(st, np.concatenate([np.zeros(SR // 2, np.float32), _speech(5), np.zeros(SR, np.float32)]))
    assert [w for ws, _ in got for w in ws] == [name(k) for k in range(1, 6)]
    assert got[-1][1] is True


def test_hypothesis_final_period_is_not_trusted_until_speech_goes_on():
    """ "The art of war, then." ở cuối giả thuyết: chốt "then" không dấu chấm (model tưởng hết câu vì hết đệm)."""
    from live_translate.asr.streamer import Utterance
    st = StreamingTranscriber(FakeRec(), EnergyVad(-60), VadCfg(), AsrCfg(), lambda *a: None)
    u = Utterance(0.0)
    hyp = lambda text, end: [Word(t, i * 0.4, i * 0.4 + 0.35) for i, t in enumerate(text.split())][:int(end / 0.4)]  # noqa: E731
    st._apply(u, hyp("The art of war, then.", 2.0), 2.5, False)
    new = st._apply(u, hyp("The art of war, then.", 2.0), 2.7, False)
    assert [w.text for w in new] == ["The", "art", "of", "war,", "then"]


def test_punctuation_token_does_not_stretch_the_word():
    ws = tokens_to_words([" ne", "glect", "ed", ".", " The"], [0.40, 0.56, 0.72, 1.60, 1.84], 2.5)
    assert [w.text for w in ws] == ["neglected.", "The"]
    assert ws[0].end < 1.0                                    # dấu chấm đặt muộn 0.9 s không kéo dài từ


class _FakeAsrServer:
    """Bản thu nhỏ của server/asr_server.py (phần giữ đệm theo phiên), để thử giao thức phía laptop."""

    def __init__(self):
        self.sess = {}
        self.decoded = []
        self.bytes = []

    def post(self, url, data=None, headers=None, timeout=None):
        x = np.frombuffer(data, "<i2").astype(np.float32) / 32768
        self.bytes.append(len(data))
        sid = headers.get("X-LT-Session")
        code = 200
        if sid:
            start, frm = int(headers["X-LT-Start"]), int(headers["X-LT-From"])
            if frm != start:
                s = self.sess.get(sid)
                if s is None or s[0] > start or s[0] + len(s[1]) != frm:
                    code = 409
                else:
                    x = np.concatenate([s[1][start - s[0]:], x])
            if code == 200:
                self.sess[sid] = (start, x)
        if code == 200:
            self.decoded.append(x)

        class R:
            status_code = code

            def raise_for_status(self):
                assert code == 200

            def json(self):
                return {"tokens": [], "timestamps": []}
        return R()


def test_remote_recognizer_sends_only_new_audio():
    from live_translate.asr.recognizer import RemoteRecognizer
    srv = _FakeAsrServer()
    rec = RemoteRecognizer.__new__(RemoteRecognizer)
    rec.url, rec.timeout, rec.s, rec.sessions, rec.sid, rec._have, rec.sent = "x", 1, srv, True, "abc", None, 0
    audio = (np.arange(SR * 10) % 200 / 400).astype(np.float32)          # 10 giây, mỗi mẫu nhận ra được
    same = lambda a, b: len(a) == len(b) and float(np.abs(a - b).max()) < 1e-3    # noqa: E731
    rec.transcribe(audio[0:SR * 6], 0)                                   # lần đầu: gửi cả đệm 6 s
    rec.transcribe(audio[0:SR * 6 + 3200], 0)                            # dài thêm 0.2 s: chỉ gửi 0.2 s
    rec.transcribe(audio[SR:SR * 6 + 6400], SR)                          # cắt 1 s đầu, dài thêm 0.2 s nữa
    assert srv.bytes == [SR * 6 * 2, 3200 * 2, 3200 * 2]
    assert same(srv.decoded[-1], audio[SR:SR * 6 + 6400])
    srv.sess.clear()                                                     # máy chủ khởi động lại: mất đệm
    rec.transcribe(audio[SR:SR * 7], SR)
    assert srv.bytes[-2:] == [(SR * 7 - SR * 6 - 6400) * 2, SR * 6 * 2]  # gửi phần mới -> 409 -> gửi lại cả đệm
    assert same(srv.decoded[-1], audio[SR:SR * 7])
    rec.transcribe(audio[SR * 8:SR * 10], SR * 8)                        # đệm mới hẳn (không nối tiếp): gửi cả
    assert srv.bytes[-1] == SR * 2 * 2 and same(srv.decoded[-1], audio[SR * 8:SR * 10])


def test_closing_punctuation_reaches_chunker_when_speaker_stops():
    """Chốt "seasons" (bỏ dấu chấm chưa chắc). Người nói ngừng thật -> chunker nhận "seasons." và đẩy mẩu đi
    (mẩu chỉ 2 từ: chờ `hold` giây xem người nói có nói tiếp không đã)."""
    from live_translate.asr.streamer import Utterance
    st = StreamingTranscriber(FakeRec(), EnergyVad(-60), VadCfg(), AsrCfg(), lambda *a: None)
    u = Utterance(0.0)
    hyp = [Word(t, i * 0.4, i * 0.4 + 0.35) for i, t in enumerate("cold and heat, times and seasons.".split())]
    st._apply(u, hyp, 2.6, False)
    new = st._apply(u, hyp, 2.8, False)
    assert new[-1].text == "seasons" and u.closing == "seasons."
    c, out, now = _chunker()
    c.on_words(_words("and seasons"), False, 100.0)
    assert out == []
    c.on_words([], True, 100.0, [], u.closing)              # đóng câu, không còn từ mới: chỉ có dấu của từ cuối
    now[0] += c.cfg.hold + 0.1
    c.tick()
    assert [x.text for x in out] == ["and seasons."]


def test_sync_mode_tightens_the_hard_cut():
    """Khớp hình 4 s: mẩu không được chờ quá 3.5 s (còn 0.5 s cho chốt + dịch + đọc), thay vì 3.75 s."""
    p, _ = _pipe(time.time)
    assert p.chunker.hard_wait is None
    p.set_sync(4.0)
    assert p.chunker.hard_wait == 3.5
    p.set_sync(0.0)
    assert p.chunker.hard_wait is None
