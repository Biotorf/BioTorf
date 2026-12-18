<script setup>
import { computed, onMounted, ref } from 'vue';
import { crmApi } from '@/api/crmClient';
import { useUiStore } from '@/stores/ui';
import { checkApi } from '@/api/commsClient';
import { usePermissions } from '@/composables/usePermissions';
import CrmRowModal from '@/components/CrmRowModal.vue';
import CrmDataTable from '@/components/CrmDataTable.vue';
import InventoryLedger from '@/components/InventoryLedger.vue';
import ManualLink from '@/components/ui/ManualLink.vue';
import { useDbStore } from '@/stores/db';

const db = useDbStore();
const ui = useUiStore();
const cleanupAvailable = ref(false);
const cleanupOpen = ref(false);
const cleanupBusy = ref(false);
const cleanupPhrase = ref('');
const cleanupError = ref('');
const ledgerRevision = ref(0);
onMounted(async () => {
  if (ui.role !== 'director') return;
  try {
    cleanupAvailable.value = (await crmApi.warehouseCleanupStatus()).available;
  } catch { /* The cleanup action is available only when the server confirms it. */ }
});

async function cleanupWarehouse() {
  if (cleanupBusy.value || cleanupPhrase.value !== 'ОЧИСТИТЬ СКЛАД') return;
  cleanupBusy.value = true;
  cleanupError.value = '';
  try {
    await db.cleanupWarehouse(cleanupPhrase.value);
    cleanupAvailable.value = false;
    cleanupOpen.value = false;
    editing.value = null;
    ledgerRevision.value += 1;
    deleteNotice.value = 'Складские разделы очищены.';
  } catch (error) {
    cleanupError.value = error.message;
  } finally {
    cleanupBusy.value = false;
  }
}

const { canEdit } = usePermissions();
const deleting = ref(null);
const editing = ref(null);
const deleteError = ref('');
const deleteNotice = ref('');
async function removeLegacy(row) {
  if (deleting.value || !canEdit('warehouse')) return;
  if (!confirm(`Удалить строку «${row.batch || row.lot || row.sku || row.id}» из прежнего реестра?`)) return;
  deleting.value = row.id;
  deleteError.value = '';
  deleteNotice.value = '';
  try {
    if (!(await checkApi({ force:true }))) throw new Error('Сервер недоступен. Обновите страницу и повторите удаление.');
    await db.deleteRow('warehouse', row.id);
    deleteNotice.value = 'Строка удалена из прежнего реестра.';
  } catch (error) {
    deleteError.value = error.message;
  } finally {
    deleting.value = null;
  }
}
const legacyMode = ref(false);
const legacyRows = computed(() => (Array.isArray(db.warehouse) ? db.warehouse : [])
  .filter((row) => row && typeof row === 'object' && row.id));
</script>

<template>
  <div>
    <div class="pagehead">
      <div>
        <h1>Склад</h1>
        <ManualLink />
        <div class="subtitle">Остатки сырья и готовой продукции по партиям</div>
      </div>
    </div>

    <button v-if="cleanupAvailable && !cleanupOpen" type="button" class="btn danger-text" @click="cleanupOpen = true">
      Очистить складские разделы
    </button>
    <form v-if="cleanupOpen" class="panel legacy-warehouse" @submit.prevent="cleanupWarehouse">
      <h2>Очистить складские разделы</h2>
      <p>Будут удалены каталог, рецептуры, производство, поставки, отгрузки, остатки и движения. Операция необратима.</p>
      <label>Введите «ОЧИСТИТЬ СКЛАД»
        <input v-model="cleanupPhrase" class="input" :disabled="cleanupBusy" autocomplete="off" />
      </label>
      <div class="actionbar">
        <button type="submit" class="btn danger-text" :disabled="cleanupBusy || cleanupPhrase !== 'ОЧИСТИТЬ СКЛАД'">Удалить данные</button>
        <button type="button" class="btn ghost" :disabled="cleanupBusy" @click="cleanupOpen = false">Отмена</button>
      </div>
      <p v-if="cleanupError" role="alert">{{ cleanupError }}</p>
    </form>
    <p v-if="deleteError" class="note danger-text" role="alert">{{deleteError}}</p>
    <p v-if="deleteNotice" class="note" role="status">{{deleteNotice}}</p>
    <CrmRowModal v-if="editing" :key="editing.id" inline coll="warehouse" :record="editing" @close="editing = null" />
    <InventoryLedger :key="ledgerRevision" @legacy-mode="legacyMode = $event">
      <template #legacy>
        <h2>Прежний складской реестр</h2>
        <p class="mini">Правки в прежнем реестре сохраняются отдельно от складского журнала.</p>
        <CrmDataTable v-if="legacyRows.length" coll="warehouse" :rows="legacyRows">
          <template v-if="canEdit('warehouse')" #actions="{row}">
            <button type="button" class="btn slim ghost" :disabled="!!deleting" @click="editing = row">Изменить</button>
            <button type="button" class="btn slim ghost danger-text" :disabled="!!deleting" @click="removeLegacy(row)">
              {{deleting === row.id ? 'Удаляем…' : 'Удалить'}}
            </button>
          </template>
        </CrmDataTable>
        <p v-else class="empty">В прежнем реестре нет доступных записей.</p>
      </template>
    </InventoryLedger>

    <details v-if="!legacyMode && legacyRows.length" class="legacy-warehouse">
      <summary>Прежний складской реестр · справочно ({{ legacyRows.length }})</summary>
      <p class="mini">Эти строки не участвуют в остатках журнала. Для переноса сверьте партии и внесите начальные остатки.</p>
      <CrmDataTable coll="warehouse" :rows="legacyRows">
          <template v-if="canEdit('warehouse')" #actions="{row}">
            <button type="button" class="btn slim ghost" :disabled="!!deleting" @click="editing = row">Изменить</button>
            <button type="button" class="btn slim ghost danger-text" :disabled="!!deleting" @click="removeLegacy(row)">
              {{deleting === row.id ? 'Удаляем…' : 'Удалить'}}
            </button>
          </template>
        </CrmDataTable>
    </details>
  </div>
</template>

<style scoped>
.legacy-warehouse { margin-top: 20px; }
.legacy-warehouse summary { cursor: pointer; }
.legacy-warehouse p { margin: 8px 0; }
</style>
