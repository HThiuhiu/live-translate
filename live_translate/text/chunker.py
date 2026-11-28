"""Gom từ đã chốt thành mẩu câu để dịch. Cân giữa trễ thấp (đẩy sớm) và dịch đúng (đủ ý).

Luật, theo thứ tự:
1. Gặp dấu hết câu (. ? !) -> đẩy tới đó.
2. Gặp dấu ngắt (, ; :) và đã đủ `clause_words` từ -> đẩy tới đó.
2b. Đã có `eager_words` từ mà chưa gặp dấu -> cắt ngay TRƯỚC từ nối (and, but, which, how, ...).
3. Dài quá `max_words` -> ép cắt (ưu tiên chỗ có dấu ngắt).
4. Người nói ngừng (final) -> đẩy hết; mẩu quá ngắn thì chờ `hold` giây để gộp với phần sau.
5. Từ cũ nhất chờ quá `max_wait` giây -> ép đẩy.

Giảng bài, nói tự nhiên hay ngừng giữa câu, và model nhận giọng hay đặt dấu chấm ở chỗ ngừng ("have borne." rồi
"that out."). Nên:
- Dấu chấm mà từ ngay sau viết thường = chỗ ngừng, không phải hết câu: không cắt, và bỏ dấu chấm đó trước khi dịch.
- Câu 1-2 từ ở cuối khi người nói ngừng: chờ `hold` giây để gộp, trừ câu trả lời ngắn đứng riêng được ("Okay.", "Right?").
- Mẩu chỉ gồm "and / or / but / so": chờ gộp với phần sau; không có phần sau thì bỏ (đọc riêng chữ "và" vô nghĩa).
- Cắt ép: không để mẩu kết thúc bằng "the / a / of / through..." (lùi lại, để các từ đó sang mẩu sau).

Nhìn trước: bộ nhận giọng gửi kèm các từ nó đang thấy nhưng chưa chốt. Chunker KHÔNG đẩy các từ đó đi, chỉ dùng
để quyết sớm hơn (đã thấy 2 từ đứng sau từ nối thì cắt luôn, khỏi chờ chúng được chốt) và để khỏi cắt hỏng
(sắp tới dấu câu thì ráng chờ thêm 1 nhịp thay vì cắt giữa cụm từ).
"""
from __future__ import annotations

import re
import time
from typing import Callable

from ..config import ChunkCfg
from ..types import Unit, Word

ABBR = {"mr.", "mrs.", "ms.", "dr.", "prof.", "sr.", "jr.", "st.", "vs.", "etc.", "e.g.", "i.e.", "no.",
        "u.s.", "u.k.", "a.m.", "p.m.", "inc.", "ltd.", "co.", "fig."}
# Từ nối mở đầu 1 vế mới: cắt ngay TRƯỚC nó thì hai nửa vẫn dịch đúng. Không đưa "so / that / then" vào
# vì hay là trạng từ / đại từ ("so much", "that thing") -> cắt nhầm làm hỏng câu.
JOINERS = {"and", "but", "or", "because", "which", "who", "when", "where", "while", "if",
           "how", "why", "what", "although", "though", "unless", "until", "whether"}
FILLERS = {"uh", "um", "mm", "hmm", "mhm", "uhhuh", "ah", "oh", "er", "erm", "huh", "mmhmm", "hm"}
# Không thể đứng cuối câu: dấu chấm ngay sau là do người nói ngừng giữa chừng ("flows through a.").
DANGLING = {"a", "an", "the", "my", "your", "our", "their", "its", "very", "than",
            "and", "or", "but", "because", "although", "though", "unless", "whether"}
# Cắt ép thì lùi qua các từ này: chúng mở đầu cụm phía sau ("... flows through | a few layers").
BACKOFF = DANGLING | {"of", "to", "for", "with", "in", "on", "at", "from", "by", "about", "into", "through",
                      "over", "under", "between", "like", "as"}
# Mẩu chỉ gồm các từ này không đáng đọc riêng.
LONE = {"and", "or", "but", "so", "because", "then"}
# Câu 1-2 từ đọc riêng được ngay khi người nói ngừng.
STANDALONE = {"okay", "ok", "yes", "yeah", "yep", "no", "nope", "right", "sure", "thanks", "thank you", "all right",
              "alright", "exactly", "good", "great", "cool", "wow", "hello", "hi", "bye", "goodbye", "absolutely",
              "correct", "perfect", "of course", "got it", "i see", "me too", "not really", "go ahead"}
# Câu hỏi đuôi của câu TRƯỚC bị dồn sang đầu mẩu sau ("right? So, not only..."): bỏ, khỏi đọc "Phải không?" lạc chỗ.
TAGS = {"right?", "okay?", "ok?", "yeah?", "huh?", "correct?", "yes?", "no?"}


def ends_sentence(w: Word) -> bool:
    t = w.text.rstrip("\"')”’")
    return (t.endswith((".", "?", "!")) and t.lower() not in ABBR and not t.endswith("...")
            and not (t.endswith(".") and _key(t) in BACKOFF))


def is_open(w: Word) -> bool:
    """Từ cuối này để câu còn dở ("... in some regards to", "... powered by")."""
    return _key(w.text) in BACKOFF and not w.text.rstrip("\"')”’").endswith((",", ";", ":", "?", "!"))


def continues(text: str) -> bool:
    """Model viết thường từ này: nó hiểu đây là phần tiếp của câu trước (dấu chấm trước đó chỉ là chỗ ngừng)."""
    return text[:1].islower()


def standalone(words: list[Word]) -> bool:
    """Câu ngắn đọc riêng được: câu hỏi / câu cảm, hoặc câu trả lời ngắn quen dùng."""
    if words[-1].text.rstrip("\"')”’").endswith(("?", "!")):
        return True
    return " ".join(re.sub(r"[^a-z ]", " ", " ".join(w.text for w in words).lower()).split()) in STANDALONE


def only_lone(words: list[Word]) -> bool:
    return all(_key(w.text) in LONE | FILLERS | {""} for w in words)


def ends_clause(w: Word) -> bool:
    return w.text.rstrip("\"')”’").endswith((",", ";", ":", "—", "–"))


def _key(text: str) -> str:
    return re.sub(r"[^a-z']", "", text.lower())


def only_fillers(words: list[Word]) -> bool:
    return all(re.sub(r"[^a-z]", "", w.text.lower()) in FILLERS | {""} for w in words)


class Chunker:
    def __init__(self, cfg: ChunkCfg, on_unit: Callable[[Unit], None], clock: Callable[[], float] = time.time):
        self.cfg = cfg
        self.on_unit = on_unit
        self.clock = clock
        self.pending: list[tuple[Word, float]] = []     # (từ, wall_off lúc chốt)
        self.preview: list[str] = []                    # các từ chưa chốt (chỉ để nhìn trước)
        self.hard_wait: float | None = None             # hạn chót ép cắt (giây); None = 1.5 lần max_wait
        self._hold_until: float | None = None
        self._next_id = 1

    def on_words(self, words: list[Word], final: bool, wall_off: float,
                 preview: list[Word] | tuple = (), tail_now: str = "") -> None:
        if tail_now and self.pending:
            # Dấu câu đến muộn: từ đã chốt là "day", lần giải mã sau model viết "day," -> cập nhật để luật 1-2 chạy.
            w, off = self.pending[-1]
            if tail_now != w.text and tail_now[-1:] in ".,?!;:" and _key(tail_now) == _key(w.text):
                self.pending[-1] = (Word(tail_now, w.start, w.end), off)
        self.preview = [] if final else [w.text for w in preview]
        self.pending += [(w, wall_off) for w in words]
        if words:
            self._hold_until = None
        while True:
            cut = self._find_cut(final)
            if cut is None:
                break
            self._flush(cut, final and cut == len(self.pending))
        if final and self.pending:
            # mẩu ngắn còn sót, hoặc câu còn dở: chờ 1 chút xem người nói có nói tiếp không
            wait = self.cfg.hold_open if is_open(self.pending[-1][0]) else self.cfg.hold
            self._hold_until = self.clock() + wait

    def tick(self) -> None:
        """Gọi đều (~10 lần / giây) để xử lý các hạn chờ."""
        if not self.pending:
            return
        now = self.clock()
        if self._hold_until is not None and now >= self._hold_until:
            self._hold_until = None
            if not only_lone([w for w, _ in self.pending]):
                self._flush(len(self.pending), True)
                return
            # chỉ có "and" / "or"...: chờ tiếp phần sau; quá hạn thì luật dưới cắt, _flush bỏ đi
        if self._hold_until is not None:
            return      # người nói vừa ngừng: đang chờ (có hạn) xem có nói tiếp không, đừng cắt ép lúc này
        w, off = self.pending[0]
        age = now - (w.start + off)
        hard = self.hard_wait or self.cfg.max_wait * 1.5
        overdue = age > hard
        if overdue and age <= hard * 1.2 and (any(
                t.rstrip("\"')”’").endswith((".", "?", "!", ",", ";", ":")) for t in self.preview[:2])
                or _key(self.pending[-1][0].text) in DANGLING):
            return      # dấu câu sắp tới trong 1-2 từ nữa, hoặc đang dở cụm ("... the"): chờ thêm, đừng cắt giữa cụm
        if overdue or (age > self.cfg.max_wait and len(self.pending) >= self.cfg.min_words):
            # Quá hạn: tìm chỗ cắt đẹp; chưa có thì ráng chờ thêm tới 1.5 lần hạn rồi mới cắt đại
            # (kể cả mẩu rất ngắn: nhạc nền có thể giữ câu mở mãi, không để chữ kẹt lại).
            cut = self._soft_cut(len(self.pending), hard=overdue)
            if cut:
                self._flush(cut, False)

    def _soft_cut(self, n: int, hard: bool = True) -> int | None:
        """Điểm cắt đẹp nhất trong n từ đầu khi phải cắt giữa dòng:
        1) sau dấu ngắt gần cuối nhất; 2) ngay TRƯỚC liên từ / từ nối (and, but, which, how, ...), vì tiếng Anh
        và tiếng Việt cùng trật tự chủ-vị-tân nên cắt ở đó hai nửa vẫn dịch đúng; 3) hết cách: cắt tại n nếu `hard`."""
        for i in range(n - 1, 2, -1):
            if ends_clause(self.pending[i][0]) or ends_sentence(self.pending[i][0]):
                return i + 1
        for i in range(n - 1, 3, -1):
            if re.sub(r"[^a-z]", "", self.pending[i][0].text.lower()) in JOINERS:
                return i
        if not hard:
            return None
        k = n
        while k > 3 and _key(self.pending[k - 1][0].text) in BACKOFF:
            k -= 1          # "... flows through a" -> cắt "... flows", để "through a" sang mẩu sau
        return k

    def _find_cut(self, final: bool) -> int | None:
        n = len(self.pending)
        if n == 0:
            return None
        c = self.cfg
        seen = [w.text for w, _ in self.pending] + self.preview
        for i, (w, _) in enumerate(self.pending):
            if not ends_sentence(w):
                continue
            nxt = seen[i + 1] if i + 1 < len(seen) else ""
            if nxt and continues(nxt):
                continue                     # "have borne. | that out.": chỗ ngừng giữa câu, không phải hết câu
            if i + 1 >= c.min_words or (i + 1 >= 2 and nxt):
                return i + 1                 # đủ dài, hoặc ngay sau là câu mới viết hoa ("Thank you. So today")
            if final and i == n - 1 and standalone([x for x, _ in self.pending[:i + 1]]):
                return i + 1                 # "Okay." / "Right?": đọc luôn
            # câu 1-2 từ ở cuối, chưa biết phía sau: luật "người nói ngừng" bên dưới chờ `hold` để gộp
        for i in range(n - 1, -1, -1):
            if ends_clause(self.pending[i][0]) and i + 1 >= c.clause_words:
                return i + 1
        seen = [w.text for w, _ in self.pending] + self.preview
        if len(seen) >= c.eager_words:
            # Đã đủ dài: cắt ngay trước từ nối gần cuối nhất (vd "... talk about | how neural networks learn").
            # Phải thấy ít nhất 2 từ đứng sau từ nối, để chắc nó thật sự mở 1 vế mới; 2 từ đó (và cả từ nối) chỉ
            # cần model đã thấy, chưa cần chốt -> cắt sớm hơn ~0.5 s so với chờ chốt.
            for i in range(min(n, len(seen) - 3), c.clause_words - 1, -1):
                if re.sub(r"[^a-z]", "", seen[i].lower()) in JOINERS:
                    return i
        if n >= c.max_words:
            return self._soft_cut(c.max_words)
        if final and n >= c.min_words and not is_open(self.pending[-1][0]):
            return n
        return None

    def _flush(self, k: int, final: bool) -> None:
        items, self.pending = self.pending[:k], self.pending[k:]
        self._hold_until = None
        words = [w for w, _ in items]
        if not words or only_fillers(words) or only_lone(words):
            return
        toks = [w.text for w in words]
        if len(toks) > 1 and toks[0].lower().rstrip("\"')”’") in TAGS:
            toks = toks[1:]                  # "right? So, ..." -> "So, ..."
        for j in range(len(toks) - 1):
            t = toks[j]
            if t.endswith(".") and not t.endswith("..") and t.lower() not in ABBR and continues(toks[j + 1]):
                toks[j] = t[:-1]             # dấu chấm ở chỗ ngừng giữa câu: bỏ, để bộ dịch thấy 1 câu liền
        text = " ".join(toks)
        u = Unit(id=self._next_id, text=text,
                 t_first=words[0].start + items[0][1], t_last=words[-1].end + items[-1][1],
                 t_commit=self.clock(), final=final)
        self._next_id += 1
        self.on_unit(u)
