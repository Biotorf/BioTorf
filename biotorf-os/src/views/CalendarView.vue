<script setup>
// «Календарь» (руководство v0.9 §2, §7): все датированные события; режимы
// День / Неделя / Месяц; листание стрелками, «Сегодня»; «События периода» списком.
import { computed } from 'vue';
import { useDbStore } from '@/stores/db';
import { useUiStore } from '@/stores/ui';
import { useFormatters } from '@/composables/useFormatters';
import BackendBadge from '@/components/ui/BackendBadge.vue';
import ManualLink from '@/components/ui/ManualLink.vue';

const db = useDbStore();
const ui = useUiStore();
const { day } = useFormatters();

const MODES = ['День', 'Неделя', 'Месяц'];
const WEEKDAYS = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const addDays = (d, n) => { const x = new Date(d); x.setDate(x.getDate() + n); return x; };
const startOfWeek = (d) => addDays(d, -((d.getDay() + 6) % 7));
const sameDay = (a, b) => a.getFullYear() === b.getFullYear() && a.getMonth() === b.getMonth() && a.getDate() === b.getDate();

const anchor = computed(() => ui.calAnchor || new Date());
const mode = computed(() => ui.calMode || 'Месяц');

// ── все датированные события из реестров ────────────────────────────────
const events = computed(() => {
  const ev = [];
  for (const t of db.tasks) if (t.due) ev.push({ date: t.due, title: t.title, kind: 'task', id: t.id, meta: `Задача · ${t.owner} · ${t.status}` });
  for (const f of db.farms) if (f.next) ev.push({ date: f.next, title: `Контакт: ${f.name}`, kind: 'farm', id: f.id, meta: 'Хозяйство · следующий контакт' });
  for (const l of db.leads) if (l.next) ev.push({ date: l.next, title: `Лид: ${l.name}`, kind: 'lead', id: l.id, meta: `Лид · ${l.owner} · ${l.status}` });
  for (const j of db.journeys) if (j.next) ev.push({ date: j.next, title: `Маршрут ${j.id}: ${j.stage}`, kind: 'journey', id: j.id, meta: 'Сквозной процесс · следующее действие' });
  for (const sh of db.shipments) if (sh.planDate || sh.plannedDate) ev.push({ date: sh.planDate || sh.plannedDate, title: `Отгрузка ${sh.number}`, kind: 'shipment', id: sh.id, meta: `Доставка · ${sh.carrier || ''}` });
  return ev.map((event) => ({ ...event, date: event.date.slice(0, 10) })).sort((a, b) => a.date.localeCompare(b.date));
});

const byDate = computed(() => {
  const m = {};
  for (const e of events.value) (m[e.date] ??= []).push(e);
  return m;
});

// ── сетки ────────────────────────────────────────────────────────────────
const cells = computed(() => {
  const a = anchor.value;
  if (mode.value === 'День') return [new Date(a)];
  if (mode.value === 'Неделя') { const s = startOfWeek(a); return Array.from({ length: 7 }, (_, i) => addDays(s, i)); }
  const first = new Date(a.getFullYear(), a.getMonth(), 1);
  const start = startOfWeek(first);
  return Array.from({ length: 42 }, (_, i) => addDays(start, i));
});

const periodLabel = computed(() => {
  const a = anchor.value;
  if (mode.value === 'День') return day(iso(a));
  if (mode.value === 'Неделя') { const s = startOfWeek(a); return `${day(iso(s))} — ${day(iso(addDays(s, 6)))}`; }
  return a.toLocaleDateString('ru-RU', { month: 'long', year: 'numeric' });
});

const periodEvents = computed(() => {
  const cs = cells.value;
  const a = anchor.value;
  const lo = iso(mode.value === 'Месяц' ? new Date(a.getFullYear(), a.getMonth(), 1) : cs[0]);
  const hi = iso(mode.value === 'Месяц' ? new Date(a.getFullYear(), a.getMonth() + 1, 0) : cs.at(-1));
  return events.value.filter((e) => e.date >= lo && e.date <= hi);
});

function shift(n) {
  const a = anchor.value;
  ui.calAnchor = mode.value === 'Месяц'
    ? new Date(a.getFullYear(), a.getMonth() + n, 1)
    : addDays(a, mode.value === 'Неделя' ? n * 7 : n);
}
function today() { ui.calAnchor = new Date(); }
function openEvent(e) {
  if (e.kind === 'journey') ui.openJourney(e.id);
  else if (e.kind === 'lead') ui.openLeadCard(e.id);
  else if (e.kind === 'farm') ui.openClient(e.id);
  else ui.openRecord(e.kind, e.id);
}
</script>

<template>
  <div>
    <div class="pagehead">
      <div>
        <h1>Календарь</h1>
        <ManualLink />
        <div class="subtitle">{{ periodLabel }} · всего событий: {{ periodEvents.length }}</div>
      <BackendBadge />
      </div>
      <div class="actionbar calendar-actions">
        <button class="btn slim" @click="ui.go(ui.calendarPrev || 'dashboard')">← Назад</button>
        <select aria-label="Период календаря" class="select" v-model="ui.calMode" style="max-width:130px"><option v-for="m in MODES" :key="m">{{ m }}</option></select>
        <button class="btn slim" aria-label="Предыдущий период" @click="shift(-1)">‹</button>
        <button class="btn slim" @click="today()">Сегодня</button>
        <button class="btn slim" aria-label="Следующий период" @click="shift(1)">›</button>
      </div>
    </div>

    <section class="panel calendar-grid">
      <div v-if="mode !== 'День'" class="table" style="border:none">
        <div style="display:grid;grid-template-columns:repeat(7,1fr);text-align:center;font-weight:600;padding:6px 0">
          <span v-for="w in WEEKDAYS" :key="w">{{ w }}</span>
        </div>
      </div>
      <div :style="{ display:'grid', gridTemplateColumns: mode==='День' ? '1fr' : 'repeat(7,1fr)', gap:'1px', background:'var(--border)' }">
        <div v-for="c in cells" :key="c.toISOString()" class="cal-cell" :class="{ other: c.getMonth() !== anchor.getMonth() && mode==='Месяц', today: sameDay(c, new Date()) }">
          <div class="mini" style="font-weight:600">{{ c.getDate() }}</div>
          <button
            type="button"
            v-for="(e, i) in (byDate[iso(c)] || []).slice(0, 9)"
            :key="e.id + i"
            class="cal-ev"
            :title="e.meta"
            @click="openEvent(e)"
          >{{ e.title }}</button>
          <div v-if="(byDate[iso(c)] || []).length > 9" class="mini">…ещё {{ byDate[iso(c)].length - 9 }}</div>
        </div>
      </div>
    </section>

    <section class="panel" style="margin-top:14px">
      <div class="panel-head"><div class="panel-title">События периода</div></div>
      <p v-if="!periodEvents.length" class="empty">В выбранном периоде событий нет</p>
      <ul v-else class="agenda">
        <li v-for="(e, i) in periodEvents" :key="e.id + '-' + i">
          <button type="button" @click="openEvent(e)">
            <time :datetime="e.date">{{ day(e.date) }}</time>
            <span><strong>{{ e.title }}</strong><small>{{ e.meta }}</small></span>
          </button>
        </li>
      </ul>
    </section>
  </div>
</template>

<style scoped>
.cal-cell { background: var(--panel); min-height: 92px; padding: 6px; overflow: hidden; }
.cal-cell.other { background: var(--surface-soft); color: var(--muted); }
.cal-cell.today { outline: 2px solid var(--green); outline-offset: -2px; }
.cal-ev { display: block; width: 100%; text-align: start; color: var(--ink); border: 0; font-size: 11px; line-height: 1.25; background: var(--accent-soft); border-left: 3px solid var(--green); border-radius: 3px; padding: 1px 4px; margin-top: 3px; cursor: pointer; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.cal-ev:hover { background: var(--surface-hover); }
.agenda { list-style: none; padding: 0; margin: 0; }
.agenda button { display: grid; grid-template-columns: minmax(74px, auto) 1fr; gap: 12px; width: 100%; text-align: start; padding: 10px 6px; border: 0; border-top: 1px solid var(--border); color: var(--ink); background: transparent; }
.agenda button:hover { background: var(--surface-hover); }
.agenda small { display: block; color: var(--muted); }
.calendar-actions { flex-wrap: wrap; }
@media (max-width: 720px) { .calendar-grid { display: none; } }
</style>
