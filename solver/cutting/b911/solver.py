"""B911 checks speculative columns separately and batches minor updates."""
import math
import time

from ..model import KEYS
from ..solver import Session as BaseSession
from .trial import attach


class Session(BaseSession):
    def __init__(self, req, publish=None, stop=None, start=None):
        if isinstance(req, dict) and req.get("rotation", "free") not in ("free", "fixed", "set"):
            raise ValueError("Chế độ chiều hướng không hợp lệ.")
        super().__init__(req, publish, stop, start)
        self.engine = "b911"
        attach(self)

    def accept(self, name, result, key, mix=None):
        """Replace a version of the same plan, or add a distinct alternative."""
        t0=time.monotonic()
        score = self.check(result, mix)
        self.stats['original_calls']+=1
        self.stats['original_s']+=time.monotonic()-t0
        if not score['valid']:self.stats['original_reject']+=1
        if not score["valid"]:
            self.failures.update(score["errors"])
            return False
        value = -score["utilization_pct"]
        if any(k == key and v <= value + 1e-11 for v, k, _ in self.accepted):
            return False
        # Different generation paths can return exactly the same layout.
        if any(abs(value-v)<1e-11 and result==row["result"] for v,k,row in self.accepted):
            return False
        keep = [(v, k, row) for v, k, row in self.accepted if key != k]
        if len(keep) >= self.limit and value >= keep[-1][0] - 1e-11:
            return False
        keep.append((value, key, dict(name=name, result=result, score=score)))
        keep.sort(key=lambda entry: entry[0])
        previous=self.accepted
        self.accepted = keep[:self.limit]
        if self.publish:
            # Publish each new best and the first three alternatives immediately.
            # Merge only changes to positions 2 and 3 between those publications.
            now=self.elapsed()
            if (len(previous)<self.limit or self.accepted[0][2] is not previous[0][2]
                    or now>=getattr(self,'_republish',0.)):
                self.publish(self.response())
                self._republish=now+.16
            else:self.stats['minor_publish_merged']+=1
        return True

    def response(self,final=False):
        if not self.accepted:
            detail = self.failures.most_common(1)
            message = detail[0][0] if detail else "Thử tăng thời gian hoặc kiểm tra giới hạn bàn cắt."
            raise ValueError("Chưa tìm được phương án hợp lệ. " + message)
        elapsed = self.elapsed()
        candidates = [dict(row, score=dict(row["score"], elapsed_s=elapsed))
                      for _, _, row in self.accepted]
        markers = [m for c in candidates for m in c["score"]["markers"]]
        limits = dict(zip(KEYS, (max(max(m["spreads"]) for m in markers),
                                 max(sum(m["mix"].values()) for m in markers),
                                 math.ceil(max(m["length_mm"] for m in markers)))))
        limits.update(self.order.limits)
        warnings = []
        if len(candidates) < self.limit:
            warnings.append(f"Đã tìm được {len(candidates)}/3 phương án khác nhau trong điều kiện hiện tại.")
        return dict(task="marker" if self.single else "order", rotation=self.order.rotation,
                    limits=limits, warnings=warnings, best=0, candidates=candidates)

    def run(self):
        if self.single or self.initial is not None:
            self.marker()
        else:
            from .planner import plan
            plan(self)
        return self.response(final=True)


def solve(request, **kwargs):
    return Session(request, **kwargs).run()
