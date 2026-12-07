"""Initial demo copy.

The story baked into the seed: a live-room notice is parameterised by
``{scene, select, live {...} replay {...}}`` and an inner
``{viewerCount, plural, ...}``.  In the current Russian draft the *replay*
``one`` branch (hit at 1, 21, 31, … viewers) forgot the ``{replayUrl}``
placeholder — the replay link disappears only at those counts.  A second,
independent parity gap is an extra ``{hostName}`` in the Russian *live*
``other`` branch.

The canonical translator fix is documented in README.md and exercised by
tests/selftest.
"""
from __future__ import annotations

from datetime import datetime, timezone

SEED_MAX_COUNT = 100_000

SEED_ZH = """{scene, select,
  live {
    {viewerCount, plural,
      =0 {直播还没开始，先来占个前排位置吧！直播入口：{liveUrl}}
      other {现在有 {viewerCount} 人正在观看直播，点击进入直播间：{liveUrl}}
    }
  }
  replay {
    {viewerCount, plural,
      =0 {本场直播回放已生成，目前还没有人观看。回放链接：{replayUrl}}
      =1 {已有 {viewerCount} 人看过本场回放，回放链接：{replayUrl}}
      other {已有 {viewerCount} 人观看过本场回放，回放链接：{replayUrl}}
    }
  }
}
"""

# Current (buggy) Russian draft delivered to the proofreading page.
SEED_RU = """{scene, select,
  live {
    {viewerCount, plural,
      =0 {Трансляция ещё не началась — займите место первым! Ссылка на эфир: {liveUrl}}
      other {Сейчас трансляцию смотрят # зрителей. Ведёт эфир {hostName}. Войти в эфир: {liveUrl}}
    }
  }
  replay {
    {viewerCount, plural,
      =0 {Запись эфира уже готова, просмотров пока нет. Ссылка на запись: {replayUrl}}
      one {Запись эфира уже посмотрел # зритель.}
      few {Запись эфира уже посмотрели # зрителя. Ссылка на запись: {replayUrl}}
      many {Запись эфира уже посмотрели # зрителей. Ссылка на запись: {replayUrl}}
      other {Запись эфира доступна по ссылке: {replayUrl}}
    }
  }
}
"""

# Canonical full fix used by the self-test / README walkthrough:
#   * replay `one` gains the replay link (and keeps '#');
#   * live `other` drops the Chinese-source-absent {hostName}.
SEED_RU_FIXED = """{scene, select,
  live {
    {viewerCount, plural,
      =0 {Трансляция ещё не началась — займите место первым! Ссылка на эфир: {liveUrl}}
      other {Сейчас трансляцию смотрят # зрителей. Войти в эфир: {liveUrl}}
    }
  }
  replay {
    {viewerCount, plural,
      =0 {Запись эфира уже готова, просмотров пока нет. Ссылка на запись: {replayUrl}}
      one {Запись эфира уже посмотрел # зритель. Ссылка на запись: {replayUrl}}
      few {Запись эфира уже посмотрели # зрителя. Ссылка на запись: {replayUrl}}
      many {Запись эфира уже посмотрели # зрителей. Ссылка на запись: {replayUrl}}
      other {Запись эфира доступна по ссылке: {replayUrl}}
    }
  }
}
"""

# Minimal incremental fix: only the headline replay/one missing link.
SEED_RU_MINIMAL_FIX = SEED_RU.replace(
    "one {Запись эфира уже посмотрел # зритель.}",
    "one {Запись эфира уже посмотрел # зритель. Ссылка на запись: {replayUrl}}",
)


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def initial_data() -> dict:
    ts = now_iso()
    return {
        "version": 1,
        "created_at": ts,
        "current": {
            "zh": SEED_ZH,
            "ru": SEED_RU,
            "max_count": SEED_MAX_COUNT,
            "state": None,  # None => auto-detect live/replay select keys
            "updated_at": ts,
            "updated_by": "seed",
        },
        "revisions": [],
        "ledger": [
            {
                "id": "L-seed-1",
                "ts": ts,
                "kind": "seed",
                "detail": {
                    "message": "已载入演示用中俄现用稿：俄文回放 one 分支缺少 {replayUrl}，"
                               "直播 other 分支多出 {hostName}。",
                    "zh_chars": len(SEED_ZH),
                    "ru_chars": len(SEED_RU),
                },
            }
        ],
    }
