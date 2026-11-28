"""Gom từ đã chốt thành mẩu câu để dịch. Cân giữa trễ thấp (đẩy sớm) và dịch đúng (đủ ý).

Luật, theo thứ tự:
1. Gặp dấu hết câu (. ? !) -> đẩy tới đó.
2. Gặp dấu ngắt (, ; :) và đã đủ `clause_words` từ -> đẩy tới đó.
2b. Đã có `eager_words` từ mà chưa gặp dấu -> cắt ngay TRƯỚC từ nối (and, but, which, how, ...).
3. Dài quá `max_words` -> ép cắt (ưu tiên chỗ có dấu ngắt).
4. Người nói ngừng (final) -> đẩy hết; mẩu quá ngắn thì chờ `hold` giây để gộp với phần sau.
5. Từ cũ nhất chờ quá `max_wait` giây -> ép đẩy.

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


def ends_sentence(w: Word) -> bool:
    t = w.text.rstrip("\"')”’")
    return t.endswith((".", "?", "!")) and t.lower() not in ABBR and not t.endswith("...")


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
            # mẩu ngắn còn sót: chờ 1 chút xem người nói có nói tiếp không
            self._hold_until = self.clock() + self.cfg.hold

    def tick(self) -> None:
        """Gọi đều (~10 lần / giây) để xử lý các hạn chờ."""
        if not self.pending:
            return
        now = self.clock()
        if self._hold_until is not None and now >= self._hold_until:
            self._flush(len(self.pending), True)
            return
        w, off = self.pending[0]
        age = now - (w.start + off)
        hard = self.hard_wait or self.cfg.max_wait * 1.5
        overdue = age > hard
        if overdue and age <= hard * 1.2 and any(
                t.rstrip("\"')”’").endswith((".", "?", "!", ",", ";", ":")) for t in self.preview[:2]):
            return      # dấu câu sắp tới trong 1-2 từ nữa: chờ nó, đừng cắt giữa cụm ("the same general | conclusions")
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
        return n if hard else None

    def _find_cut(self, final: bool) -> int | None:
        n = len(self.pending)
        if n == 0:
            return None
        c = self.cfg
        for i, (w, _) in enumerate(self.pending):
            if ends_sentence(w) and (i + 1 >= 2 or (final and i == n - 1)):
                return i + 1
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
        if final and n >= c.min_words:
            return n
        return None

    def _flush(self, k: int, final: bool) -> None:
        items, self.pending = self.pending[:k], self.pending[k:]
        self._hold_until = None
        words = [w for w, _ in items]
        if not words or only_fillers(words):
            return
        text = " ".join(w.text for w in words)
        u = Unit(id=self._next_id, text=text,
                 t_first=words[0].start + items[0][1], t_last=words[-1].end + items[-1][1],
                 t_commit=self.clock(), final=final)
        self._next_id += 1
        self.on_unit(u)
