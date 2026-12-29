<script setup>
import { useFormatters } from '@/composables/useFormatters';
import { REF_KINDS, statusOptions } from '@/data/crmFields';
import CrmDataTable from '@/components/CrmDataTable.vue';
// «Задачи» (руководство v0.9 §7): реестр поручений — исполнитель, срок, статус.
// Клик по строке открывает карточку задачи; из неё — переход к связанному объекту.
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { isLate, useDbStore } from '@/stores/db';
import { useUiStore } from '@/stores/ui';
import { usePermissions } from '@/composables/usePermissions';
import BackendBadge from '@/components/ui/BackendBadge.vue';
import CrmImportModal from '@/components/CrmImportModal.vue';
import CrmRowModal from '@/components/CrmRowModal.vue';
import ManualLink from '@/components/ui/ManualLink.vue';
import DepartmentTasks from "@/components/DepartmentTasks.vue";

const rowModal = ref(null);

const importColl = ref('');   // непусто — открыта модалка импорта

const db = useDbStore();
const ui = useUiStore();
const { canEditCollection } = usePermissions();

const { day } = useFormatters();
const layout = ref('cards');
const mine = (task) => [ui.login, ui.name].filter(Boolean).includes(task.owner);
const privileged = computed(() => ['director', 'programmer'].includes(ui.role));
const scope = ref(privileged.value ? 'all' : 'mine');
const visible = computed(() => db.tasks.filter((task) => privileged.value && scope.value === 'all' || mine(task)));
function clientName(task) {
  const linked = db.data[REF_KINDS[task.refKind]]?.find((row) => row.id === task.refId);
  return db.farmById(task.farmId || linked?.farmId || (task.refKind === 'farm' && task.refId))?.name || '—';
}
function openTask(task) {
  rowModal.value = { coll: 'tasks', record: task };
}
const STATUS_OPTIONS = computed(() => ['Все', ...statusOptions('tasks', db.tasks)]);
const statusFilter = ref('Все');
const onlyLate = ref(false);
const closed = (task) => ['Выполнена', 'Отменена'].includes(task.status);

const tasks = computed(() =>
  visible.value
    .filter((t) => statusFilter.value === 'Все' || t.status === statusFilter.value)
    .filter((t) => !onlyLate.value || (!closed(t) && isLate(t.due)))
    .filter((t) => {
      const q = ui.search.toLowerCase();
      if (!q) return true;
      return [t.title, t.owner, t.status, t.priority].join(' ').toLowerCase().includes(q);
    })
);

const lateCount = computed(() => visible.value.filter((task) => !closed(task) && isLate(task.due)).length);

function newTask(kind = null, id = null, followUp = false) {
  if (!canEditCollection('tasks')) return;
  const collection = Object.hasOwn(REF_KINDS, kind) ? REF_KINDS[kind] : null;
  const linked = collection && id ? db.data[collection]?.find((row) => row.id === id) : null;
  const initialValues = { owner: privileged.value ? linked?.owner || ui.name || ui.login : ui.login || ui.name, priority: 'Средний', status: 'Открыта' };
  if (collection && id) Object.assign(initialValues, { refKind: kind, refId: id });
  if (kind === 'lead' && !followUp) initialValues.due = linked?.next || '';
  rowModal.value = { coll: 'tasks', initialValues, followUp };
}

function readTaskRoute() {
  const [view, query] = location.hash.replace(/^#\/?/, '').split('?');
  if (view !== 'tasks') return;
  const params = new URLSearchParams(query);
  if (params.get('new') !== '1') {
    rowModal.value = null;
    return;
  }
  const lead = params.get('lead');
  if (lead) newTask('lead', lead);
  else newTask(params.get('kind'), params.get('id'), params.get('followUp') === '1');
}

function recordNextDate(task) {
  const editor = rowModal.value;
  if (!editor?.followUp || !task.due || task.refKind !== editor.initialValues.refKind || task.refId !== editor.initialValues.refId) return;
  const collection = REF_KINDS[task.refKind];
  const linked = db.data[collection]?.find((row) => row.id === task.refId);
  if (linked && 'next' in linked && canEditCollection(collection)) {
    db.editEntity(task.refKind, task.refId, { next: task.due });
  }
}

function closeEditor() {
  rowModal.value = null;
  if (location.hash.startsWith('#/tasks?')) history.replaceState(history.state, '', '#/tasks');
}

onMounted(() => {
  readTaskRoute();
  window.addEventListener('hashchange', readTaskRoute);
});
onBeforeUnmount(() => window.removeEventListener('hashchange', readTaskRoute));
</script>

<template>
  <div>
    <div class="pagehead">
      <div>
        <h1 data-tour="tasks-view">Задачи</h1>
        <ManualLink />
        <div class="subtitle">Поручения с исполнителем, сроком и статусом · просрочено: <b :class="{ 'danger-text': lateCount }">{{ lateCount }}</b></div>
      <BackendBadge collection="tasks" />
      </div>
        <div class="actionbar" style="margin-top:10px">
          <button v-if="privileged" class="btn slim" @click="importColl = 'tasks'" title="Загрузить задачи из CSV/JSON">⇪ Импорт</button>
          <button v-if="canEditCollection('tasks')" class="btn primary slim" data-tour="tasks-create" @click="newTask()">＋ Создать задачу</button>
        </div></div>

    <DepartmentTasks />
    <h2>{{ scope === 'all' ? 'Все задачи' : 'Мои задачи' }}</h2>
    <div class="actionbar task-options">
      <template v-if="privileged">
        <button type="button" class="btn slim" :aria-pressed="scope === 'mine'" @click="scope = 'mine'">Мои задачи</button>
        <button type="button" class="btn slim" :aria-pressed="scope === 'all'" @click="scope = 'all'">Все задачи</button>
      </template>
      <button type="button" class="btn slim" :aria-pressed="layout === 'cards'" @click="layout = 'cards'">Карточки</button>
      <button type="button" class="btn slim" :aria-pressed="layout === 'table'" @click="layout = 'table'">Таблица</button>
    </div>
    <button v-if="rowModal" type="button" class="btn slim" @click="closeEditor">← Вернуться к списку</button>

    <CrmRowModal
      v-if="rowModal"
      inline
      :key="rowModal.record?.id || `new:${rowModal.initialValues?.refKind || ''}:${rowModal.initialValues?.refId || ''}`"
      :coll="rowModal.coll"
      :record="rowModal.record"
      :initial-values="rowModal.initialValues"
      @saved="recordNextDate"
      @close="closeEditor"
    />

    <div class="insight" style="margin-bottom:14px;flex-wrap:wrap;gap:8px">
      <input :value="ui.search" @input="ui.search = $event.target.value" class="input" style="max-width:280px" placeholder="Поиск по задаче, исполнителю…" />
      <select v-model="statusFilter" class="select" style="max-width:170px"><option v-for="s in STATUS_OPTIONS" :key="s">{{ s }}</option></select>
      <label class="mini" style="display:flex;align-items:center;gap:6px"><input type="checkbox" v-model="onlyLate" /> только просроченные</label>
    </div>

    <section v-if="layout === 'table'" class="panel">
      <CrmDataTable coll="tasks" :rows="tasks" :columns="['farmId', 'title', 'due', 'status', 'owner']"
        :open-row="openTask" empty="Задач нет.">
        <template #farmId="{ row }">{{ clientName(row) }}</template>
      </CrmDataTable>
    </section>
    <div v-else-if="tasks.length" class="task-cards">
      <button v-for="task in tasks" :key="task.id" type="button" class="panel task-card" @click="openTask(task)">
        <span v-if="clientName(task) !== '—'" class="mini">{{ clientName(task) }}</span>
        <strong>{{ task.title }}</strong>
        <span class="mini">{{ task.status }} · {{ task.due ? day(String(task.due).slice(0, 10)) : 'Без срока' }}</span>
      </button>
    </div>
    <p v-else class="empty">Задач нет.</p>

    <CrmImportModal v-if="importColl" :coll="importColl" @close="importColl = ''" />
  </div>
</template>

<style scoped>
.task-options { margin-block: 10px; }
.task-options [aria-pressed="true"] { background: var(--accent-soft); color: var(--accent-ink); }
.task-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 220px), 1fr)); gap: 12px; }
.task-card { display: grid; gap: 6px; text-align: start; color: var(--ink); }
</style>
