"""Сюжеты и хроника жизни Тихона (DESIGN 2.1, 2.2).

Жизнь идёт по реальному времени. При каждом вызове advance() код смотрит,
сколько прошло с прошлого раза:
- меньше ~10 минут: ничего особенного не случилось;
- больше: мелкие бытовые события (примерно одно на 45 минут, не больше трёх);
- больше 3 часов с прошлого шага сюжета: крупный шаг одного из сюжетов.

Скелеты и развилки сюжетов написаны здесь. Исход развилки выбирает код по
настроению и совету зрителя, записывает его и больше не меняет. Модель может
дописать детали к событию (embellish), но факты события задаёт код.
Каждое событие пишется в хронику и сдвигает настроение.
"""
from __future__ import annotations

import json
import logging
import random
from datetime import datetime, timedelta
from dataclasses import dataclass, field
from typing import Callable

from backend.clock import Clock, MSK, human_elapsed
from backend.storage.database import Database
from backend.character.mood import MoodEngine

log = logging.getLogger(__name__)

QUIET_SECONDS = 10 * 60          # меньше этого: событий нет
MINOR_EVERY_SECONDS = 45 * 60    # примерно одно мелкое событие на столько
MAX_MINOR_PER_ADVANCE = 3
PLOT_STEP_SECONDS = 3 * 3600     # крупный шаг сюжета не чаще
NIGHT_HOURS = range(1, 7)        # ночью Тихон спит, событий нет


@dataclass(frozen=True)
class Event:
    text: str
    d_energy: float = 0.0
    d_valence: float = 0.0


@dataclass(frozen=True)
class Fork:
    """Развилка: варианты исхода. bias > 0 — вариант тянется к хорошему настроению."""
    question: str
    options: dict[str, tuple[Event, float]]   # key -> (событие, bias)


@dataclass(frozen=True)
class Plot:
    id: str
    title: str
    stages: list[Event | Fork] = field(default_factory=list)


MINOR_POOL: list[Event] = [
    Event("Валентина Петровна опять поставила на подоконник блюдце молока, «просто так». Я сделал вид, что не заметил.", 0.0, 0.08),
    Event("Помог Гене сгрести листья у подъезда, потом пили чай у него в каморке.", -0.05, 0.08),
    Event("Барон уронил с полки мою кружку. Не разбилась, но я ему всё высказал.", 0.03, -0.05),
    Event("Ходил в «Пятёрочку», а там кассы самообслуживания. Пять минут спорил с автоматом про «неопознанный товар».", 0.0, -0.08),
    Event("Гулял в Кузьминском парке, у пруда утки, кормил их батоном.", 0.05, 0.07),
    Event("Лера починила мне микрофон, оказалось, штекер не до конца вставлен. Стыдно.", 0.0, 0.03),
    Event("Чинил хозяйке капающий кран. Справился без всяких приложений.", 0.04, 0.08),
    Event("Читал вечером Гоголя, «Старосветских помещиков». Расчувствовался.", -0.05, 0.05),
    Event("Соседи сверху опять сверлили с утра.", 0.05, -0.07),
    Event("Нашёл в шкафу старую варежку. Чуть не переехал в неё по привычке.", 0.0, 0.04),
    Event("Валентина Петровна рассказывала про своих учеников, полчаса слушал.", -0.03, 0.05),
    Event("Отключали горячую воду, грел в кастрюле, как в старые времена.", 0.0, -0.04),
    Event("Барон спал у меня на коленях весь вечер, и я не смел пошевелиться.", -0.05, 0.06),
    Event("Видел у метро рекламу умной колонки. Отвернулся.", 0.0, -0.06),
    Event("Гена показывал фотографии своего станка, на котором раньше работал. Помолчали.", -0.03, -0.02),
    Event("Испёк блины. Первый комом, остальные ничего.", 0.03, 0.07),
    Event("Шёл дождь, весь день просидел дома.", -0.06, -0.03),
    Event("В подъезде повесили объявление про собрание жильцов. Схожу, послушаю.", 0.02, 0.0),
    Event("Чат в игре сегодня пустой, только бот здоровается. Грустновато.", -0.02, -0.05),
    Event("Валентина Петровна угостила пирогом с капустой.", 0.04, 0.08),
    Event("Разбирал провода под столом, нашёл три лишних. Откуда они берутся?", 0.0, -0.02),
    Event("Лера забегала за солью и рассказала, что учит новый язык программирования.", 0.02, 0.04),
]

PLOTS: list[Plot] = [
    Plot("channel", "Канал", [
        Event("Посмотрел статистику канала: за неделю три зрителя, и один из них, кажется, Лера.", 0.0, -0.06),
        Event("Лера сказала, что рекомендации меня не показывают, потому что алгоритм любит «вовлечённость». Опять машина решает.", 0.0, -0.08),
        Fork("Сделать канал «как надо» по советам из интернета или оставить, как душа велит?", {
            "trend": (Event("Попробовал кричащие заголовки и яркую картинку к стриму. Зрителей чуть прибавилось, а на душе неловко.", 0.05, -0.02), -0.3),
            "soul": (Event("Решил ничего не менять: стримлю, как умею, без кривляний. Пусть ко мне приходят свои.", 0.0, 0.06), 0.3),
        }),
        Event("Появился постоянный зритель, заходит почти каждый вечер. Седьмой подписчик!", 0.06, 0.1),
        Event("Пришёл первый донат, сорок девять рублей с подписью «на молоко». Чуть не прослезился.", 0.08, 0.15),
    ]),
    Plot("lera", "Лера", [
        Event("Леру позвали на первое собеседование, на стажировку. Боится, что её не возьмут, раз всё пишет ИИ.", 0.0, -0.04),
        Event("Гоняли с Лерой вопросы для собеседования. Я ничего не понимаю, но делал серьёзное лицо.", 0.03, 0.04),
        Fork("Лера сомневается, идти ли вообще. Отговорить её от волнения или подтолкнуть?", {
            "push": (Event("Сказал Лере: иди, не робей, хуже не будет. Пошла.", 0.04, 0.05), 0.4),
            "calm": (Event("Сказал Лере, что мир не рухнет, даже если не возьмут. Она успокоилась и пошла.", 0.0, 0.02), -0.2),
        }),
        Event("Лера сходила на собеседование. Говорит, спрашивали, как она проверяет код за нейросетью.", 0.0, 0.03),
        Event("Леру взяли на стажировку! Отпраздновали чаем с пирогом Валентины Петровны.", 0.06, 0.12),
    ]),
    Plot("old_flat", "Старая квартира", [
        Event("Встретил у метро бывшего соседа: говорит, в моей старой квартире умный дом глючит, свет сам мигает по ночам.", 0.03, 0.04),
        Event("Узнал, что новые хозяева уже дважды вызывали мастера. Не помогает.", 0.0, 0.03),
        Fork("Вернуться и навести порядок или гордость не позволяет?", {
            "help": (Event("Сходил тайком в старую квартиру, поговорил с проводкой по-свойски. Свет мигать перестал. Никто не узнал.", -0.05, 0.08), 0.3),
            "pride": (Event("Не пошёл. Меня не позвали, вот пусть их колонка и разбирается.", 0.0, -0.04), -0.3),
        }),
        Event("Слышал, что в старой квартире всё наладилось. Смешанные чувства.", 0.0, 0.02),
    ]),
]
PLOTS_BY_ID = {p.id: p for p in PLOTS}


@dataclass
class Happened:
    kind: str           # minor / plot
    text: str
    happened_at: float
    plot_id: str | None = None
    stage: int | None = None


class Stories:
    def __init__(self, db: Database, mood: MoodEngine, clock: Clock | None = None,
                 rng: random.Random | None = None,
                 embellish: Callable[[str], str] | None = None):
        self.db = db
        self.mood = mood
        self.clock = clock or mood.clock
        self.rng = rng or random.Random()
        self.embellish = embellish

    # --- состояние сюжетов ---------------------------------------------
    def plot_stage(self, plot_id: str) -> tuple[int, dict]:
        row = self.db.get_plot(plot_id)
        if row is None:
            return 0, {}
        return row["stage"], json.loads(row["outcome"] or "{}")

    def is_done(self, plot_id: str) -> bool:
        stage, _ = self.plot_stage(plot_id)
        return stage >= len(PLOTS_BY_ID[plot_id].stages)

    def set_advice(self, plot_id: str, option: str) -> bool:
        """Совет зрителя к ближайшей развилке. Учтётся при выборе исхода."""
        plot = PLOTS_BY_ID.get(plot_id)
        if plot is None:
            return False
        stage, _ = self.plot_stage(plot_id)
        nxt = next((s for s in plot.stages[stage:] if isinstance(s, Fork)), None)
        if nxt is None or option not in nxt.options:
            return False
        self.db.set_world(f"advice:{plot_id}", option)
        return True

    def pending_forks(self) -> list[dict]:
        """Ближайшие развилки незавершённых сюжетов (для анализа совета зрителя)."""
        out = []
        for plot in PLOTS:
            stage, _ = self.plot_stage(plot.id)
            nxt = next((s for s in plot.stages[stage:] if isinstance(s, Fork)), None)
            if nxt is not None:
                out.append({"plot_id": plot.id, "question": nxt.question, "options": list(nxt.options)})
        return out

    # --- продвижение ----------------------------------------------------
    def advance(self) -> list[Happened]:
        now = self.clock.now()
        last_raw = self.db.get_world("last_advance")
        if last_raw is None:
            self.db.set_world("last_advance", repr(now))
            self.db.set_world("last_plot_step", repr(now))
            return []
        last = float(last_raw)
        elapsed = now - last
        if elapsed < QUIET_SECONDS:
            return []

        events: list[Happened] = []
        n_minor = min(MAX_MINOR_PER_ADVANCE, int(elapsed // MINOR_EVERY_SECONDS))
        if n_minor == 0 and self.rng.random() < elapsed / MINOR_EVERY_SECONDS:
            n_minor = 1
        for ts in sorted(self._awake_times(last, now, n_minor)):
            ev = self._pick_minor()
            if ev is not None:
                events.append(self._record("minor", ev, ts))

        last_plot = float(self.db.get_world("last_plot_step") or last)
        if now - last_plot >= PLOT_STEP_SECONDS:
            step = self._plot_step(last, now)
            if step is not None:
                events.append(step)
                self.db.set_world("last_plot_step", repr(now))

        self.db.set_world("last_advance", repr(now))
        events.sort(key=lambda e: e.happened_at)
        return events

    def _awake_segments(self, start: float, end: float) -> list[tuple[float, float]]:
        """Куски промежутка, когда Тихон не спит (вне NIGHT_HOURS по Москве)."""
        segs = []
        t = start
        while t < end:
            dt = datetime.fromtimestamp(t, MSK)
            nxt = min(end, (dt.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)).timestamp())
            if dt.hour not in NIGHT_HOURS:
                if segs and abs(segs[-1][1] - t) < 1e-6:
                    segs[-1] = (segs[-1][0], nxt)
                else:
                    segs.append((t, nxt))
            t = nxt
        return segs

    def _awake_times(self, start: float, end: float, n: int) -> list[float]:
        segs = self._awake_segments(start, end)
        total = sum(b - a for a, b in segs)
        if total <= 0 or n <= 0:
            return []
        out = []
        for _ in range(n):
            x = self.rng.uniform(0, total)
            for a, b in segs:
                if x <= b - a:
                    out.append(a + x)
                    break
                x -= b - a
        return out

    def _pick_minor(self) -> Event | None:
        recent = {r["text"] for r in self.db.chronicle(limit=12)}
        fresh = [e for e in MINOR_POOL if not any(r.startswith(e.text[:40]) for r in recent)]
        return self.rng.choice(fresh or MINOR_POOL)

    def _plot_step(self, start: float, end: float) -> Happened | None:
        active = [p for p in PLOTS if not self.is_done(p.id)]
        if not active:
            return None
        plot = self.rng.choice(active)
        stage, outcome = self.plot_stage(plot.id)
        node = plot.stages[stage]
        if isinstance(node, Fork):
            key = self._choose(plot.id, node)
            outcome[str(stage)] = key
            self.db.set_world(f"advice:{plot.id}", "")  # совет использован
            ev = node.options[key][0]
        else:
            ev = node
        times = self._awake_times(start, end, 1)
        if not times:  # весь промежуток Тихон спал: шаг сюжета подождёт
            return None
        h = self._record("plot", ev, times[0], plot.id, stage)
        self.db.save_plot(plot.id, stage + 1, json.dumps(outcome, ensure_ascii=False))
        return h

    def _choose(self, plot_id: str, fork: Fork) -> str:
        advice = self.db.get_world(f"advice:{plot_id}")
        if advice in fork.options:
            return advice
        valence = self.mood.current().valence
        keys = list(fork.options)
        weights = [max(0.05, 1.0 + fork.options[k][1] * valence * 2) for k in keys]
        return self.rng.choices(keys, weights=weights)[0]

    def _record(self, kind: str, ev: Event, ts: float, plot_id: str | None = None,
                stage: int | None = None) -> Happened:
        text = ev.text
        if self.embellish is not None:
            try:
                extra = (self.embellish(text) or "").strip()
                if extra and len(extra) < 400:
                    text = extra
            except Exception as exc:  # детали от модели необязательны
                log.warning("embellish failed: %s", exc)
        self.db.add_chronicle(kind, text, ts, plot_id=plot_id, stage=stage)
        self.mood.apply(ev.d_energy, ev.d_valence, cause=text[:120], cause_kind="event")
        return Happened(kind, text, ts, plot_id, stage)

    # --- для промпта ----------------------------------------------------
    def chronicle_lines(self, limit: int = 8, since: float | None = None) -> list[str]:
        now = self.clock.now()
        return [f"{human_elapsed(now - r['happened_at'])} назад: {r['text']}"
                for r in self.db.chronicle(limit=limit, since=since)]

    def plots_summary(self) -> list[str]:
        out = []
        for plot in PLOTS:
            stage, outcome = self.plot_stage(plot.id)
            if stage == 0:
                status = "ещё не начался"
            elif stage >= len(plot.stages):
                status = "закончился"
            else:
                status = f"идёт, шаг {stage} из {len(plot.stages)}"
            out.append(f"{plot.title}: {status}")
        return out
