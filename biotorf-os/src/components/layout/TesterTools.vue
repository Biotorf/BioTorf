<script setup>
import { computed, onMounted, ref } from 'vue';
import { testerApi } from '@/api/crmClient';

const tables = ref({});
const table = ref('');
const rows = ref([]);
const recordId = ref('');
const draft = ref('{}');
const busy = ref(false);
const error = ref('');
const notice = ref('');
const selected = computed(() => rows.value.find((row) => row.id === recordId.value));

function resetDraft() {
  recordId.value = '';
  draft.value = '{}';
}

async function run(action) {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  notice.value = '';
  try {
    await action();
  } catch (failure) {
    error.value = failure.message;
  } finally {
    busy.value = false;
  }
}

async function loadTable() {
  rows.value = [];
  resetDraft();
  if (table.value) rows.value = await testerApi.records(table.value);
}

onMounted(() => run(async () => {
  tables.value = await testerApi.tables();
}));

function selectRecord(event) {
  const row = rows.value.find((item) => item.id === event.target.value);
  if (!row) {
    resetDraft();
    return;
  }
  recordId.value = row.id;
  draft.value = JSON.stringify(row, null, 2);
}

function save() {
  return run(async () => {
    const record = JSON.parse(draft.value);
    if (!record || typeof record !== 'object' || Array.isArray(record)) {
      throw new Error('Вставьте JSON-объект записи.');
    }
    const id = recordId.value.trim();
    await testerApi.save(table.value, id, record);
    rows.value = await testerApi.records(table.value);
    draft.value = JSON.stringify(rows.value.find((item) => item.id === id), null, 2);
    notice.value = 'Запись сохранена в тестовой базе. Откройте нужный раздел заново, чтобы увидеть изменения.';
  });
}

function remove() {
  if (!selected.value || !confirm('Удалить эту запись из тестовой базы?')) return;
  return run(async () => {
    await testerApi.remove(table.value, recordId.value);
    await loadTable();
    notice.value = 'Запись удалена из тестовой базы.';
  });
}
</script>

<template>
  <form class="tester-editor" @submit.prevent="save">
    <p>Прямое редактирование тестовой базы. Можно создать запись, заменить её содержимое или удалить проведённый документ.</p>
    <label>Таблица
      <select v-model="table" class="select" :disabled="busy" required @change="run(loadTable)">
        <option value="">Выберите таблицу</option>
        <option v-for="(label, name) in tables" :key="name" :value="name">{{ label }}</option>
      </select>
    </label>
    <label>Запись
      <select :value="selected?.id || ''" class="select" :disabled="busy || !table" @change="selectRecord">
        <option value="">Создать запись</option>
        <option v-for="row in rows" :key="row.id" :value="row.id">{{ row.name || row.title || row.number || row.id }}</option>
      </select>
    </label>
    <label>ID записи <input v-model="recordId" class="input" required maxlength="120" :disabled="busy || !table" /></label>
    <label>Содержимое JSON
      <textarea v-model="draft" class="input" spellcheck="false" rows="12" :disabled="busy || !table"></textarea>
    </label>
    <div class="actionbar">
      <button type="submit" class="btn primary" :disabled="busy || !table || !recordId.trim()">Сохранить</button>
      <button type="button" class="btn danger-text" :disabled="busy || !selected" @click="remove">Удалить запись</button>
    </div>
    <p v-if="notice" role="status">{{ notice }}</p>
    <p v-if="error" class="danger-text" role="alert">{{ error }}</p>
  </form>
</template>

<style scoped>
.tester-editor { display: grid; gap: 12px; }
.tester-editor label { display: grid; gap: 4px; }
.tester-editor textarea { width: 100%; font-family: monospace; }
</style>
