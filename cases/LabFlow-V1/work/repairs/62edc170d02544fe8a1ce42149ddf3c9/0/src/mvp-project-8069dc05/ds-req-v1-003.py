"""实时只读日历查询；store={'labs':{id:{'open_time','close_time'}},'reservations':[...]}，区间左闭右开。"""
import re
from datetime import date


class QueryError(Exception):
    def __init__(self, status, code):
        self.status, self.code = status, code
        super().__init__(code)


def _m(value, closing=False):
    if not isinstance(value, str) or not re.fullmatch(r"\d{2}:\d{2}", value):
        raise QueryError(422, "invalid_time")
    hour, minute = map(int, value.split(":"))
    if minute > 59 or hour > 24 or (hour == 24 and (minute or not closing)):
        raise QueryError(422, "invalid_time")
    return hour * 60 + minute


def _c(minutes):
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def query_calendar(store, lab_id, day, start=None, end=None, authenticated=False):
    """预约含 lab_id/date/start/end/status；仅 approved 占用，不写 store。"""
    if not authenticated:
        raise QueryError(401, "authentication_required")
    try:
        if not isinstance(lab_id, str) or not lab_id:
            raise QueryError(422, "invalid_lab")
        if not isinstance(day, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", day):
            raise QueryError(422, "invalid_date")
        date.fromisoformat(day)
        cfg = store["labs"][lab_id]
        opening = _m(cfg["open_time"])
        closing = _m(cfg["close_time"], True)
        if opening >= closing or (start is None) != (end is None):
            raise QueryError(422, "invalid_range")
        qs = opening if start is None else _m(start)
        qe = closing if end is None else _m(end, True)
        if qs < opening or qe > closing or qs >= qe:
            raise QueryError(422, "outside_opening_hours")
        busy = []
        for r in store.get("reservations", []):
            if r.get("status") != "approved" or r.get("lab_id") != lab_id or r.get("date") != day:
                continue
            a, b = _m(r["start"]), _m(r["end"], True)
            if a >= b:
                raise QueryError(422, "invalid_reservation")
            if a < qe and b > qs:
                busy.append((max(a, qs), min(b, qe)))
        merged = []
        for a, b in sorted(busy):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        free, cursor = [], qs
        for a, b in merged:
            if cursor < a:
                free.append((cursor, a))
            cursor = max(cursor, b)
        if cursor < qe:
            free.append((cursor, qe))
        intervals = lambda xs: [{"start": _c(a), "end": _c(b)} for a, b in xs]
        return {"lab_id": lab_id, "date": day, "open_time": cfg["open_time"],
                "close_time": cfg["close_time"], "busy": intervals(merged), "free": intervals(free)}
    except QueryError:
        raise
    except (KeyError, TypeError, ValueError, AttributeError):
        raise QueryError(422, "invalid_query")
