<script setup>
import { packageLabel } from '@/data/stockCatalog';
import { computed, inject, onMounted, ref } from 'vue';
import { useDbStore } from '@/stores/db';
import { usePermissions } from '@/composables/usePermissions';
import { useFormatters } from '@/composables/useFormatters';
import { crmPhotoLink } from '@/utils/crmPhotoLink';
import { statusOptions } from '@/data/crmFields';
import CrmDataTable from '@/components/CrmDataTable.vue';
import CrmRowModal from '@/components/CrmRowModal.vue';
import StatusPill from '@/components/ui/StatusPill.vue';

const db = useDbStore();
const trainingActive = inject('trainingActive', ref(false));
const { canEditCollection } = usePermissions();
const { day } = useFormatters();
const batchDate = (value) => value ? day(String(value).slice(0, 10)) : '';
const rowOpen = ref(null);
const syncing = ref(true);
const syncError = ref('');
async function refreshReceipts() {
  syncing.value = true;
  syncError.value = '';
  try {
    if (!await db.syncLogistics({ uploadPending: !trainingActive.value })) throw new Error();
  } catch {
    syncError.value = 'Не удалось обновить данные приёмки сырья.';
  } finally {
    syncing.value = false;
  }
}
onMounted(refreshReceipts);
const display = ref('cards');
const statusFilter = ref('Все');
const source = computed(() => db.data.production || []);
const statuses = computed(() => ['Все', ...statusOptions('production', source.value)]);
const rows = computed(() => source.value.filter((row) => statusFilter.value === 'Все' || row.status === statusFilter.value));
</script>

<template>
  <section>
    <div class="pagehead">
      <div>
        <h1 data-tour="production-view">Производство</h1>
        <p class="subtitle">Планируйте выпуск по заказам и проводите выпуск по рецептуре.</p>
      </div>
      <button v-if="canEditCollection('production')" class="btn primary" data-tour="production-create" @click="rowOpen = { record: null }">Новая партия</button>
    </div>
    <CrmRowModal
      v-if="rowOpen"
      inline
      :key="rowOpen.record?.id || 'new'"
      coll="production"
      :record="rowOpen.record"
      @close="rowOpen = null"
    />

    <p v-if="syncing" role="status">Обновляем данные приёмки сырья…</p>
    <div v-if="syncError" class="note">
      <span class="danger-text" role="alert">{{ syncError }}</span>
      <button type="button" class="btn slim" @click="refreshReceipts">Повторить</button>
    </div>
    <div class="toolbar">
      <label>Статус
        <select v-model="statusFilter" class="select"><option v-for="status in statuses" :key="status">{{ status }}</option></select>
      </label>
      <a href="#/products">Товары и рецептуры</a>
      <a href="#/shipments?kind=supply">Поступления сырья</a>
      <div class="actionbar" role="group" aria-label="Вид списка">
        <button v-for="option in [{ id: 'cards', label: 'Карточки' }, { id: 'table', label: 'Таблица' }]" :key="option.id"
          type="button" class="btn slim" :class="{ primary: display === option.id }"
          :aria-pressed="display === option.id" @click="display = option.id">{{ option.label }}</button>
      </div>
    </div>
    <div v-if="display === 'cards' && rows.length" class="batch-grid">
      <article v-for="row in rows" :key="row.id" class="panel batch">
        <header>
          <h2>{{ db.skuById(row.sku)?.name || row.product || 'Производственная партия' }}</h2>
          <StatusPill :status="row.status" />
        </header>
        <p class="subtitle">{{ [row.lot || row.batch, batchDate(row.date), row.orderId ? 'Под заказ' : ''].filter(Boolean).join(' · ') }}</p>
        <p v-if="row.qty || row.plannedVolumeL"><strong>План</strong> {{ row.qty ?? '—' }} {{ packageLabel({ ...db.skuById(row.sku), ...row }, row.unit) }} <span v-if="row.plannedVolumeL">· {{ row.plannedVolumeL }} л</span></p>
        <p v-if="row.stockEventId" class="mini">{{ row.stockReversed ? 'Выпуск сторнирован' : 'Проведено · см. журнал склада' }}</p>
        <p v-if="row.materialsCost != null" class="mini">Расход по себестоимости: {{ row.materialsCost }} сом<span v-if="row.unitCost != null"> · {{ row.unitCost }} сом за {{ packageLabel({ ...db.skuById(row.sku), ...row }, row.unit) }}</span></p>
        <p v-if="row.actualQty != null"><strong>Выпуск</strong> {{ row.actualQty }} {{ packageLabel({ ...db.skuById(row.sku), ...row }, row.unit) }} · {{ row.qcStatus || 'Контроль ожидается' }}</p>
        <div class="actionbar">
          <button v-if="canEditCollection('production')" class="btn slim" @click="rowOpen = { record: row }">{{ row.status === 'Завершено' ? 'Открыть партию' : 'Заполнить партию' }}</button>
          <a class="btn slim ghost" :href="crmPhotoLink('production', row.id)">Фото партии</a>
        </div>
      </article>
    </div>
    <p v-if="display === 'cards' && !rows.length && !syncing && !syncError" class="empty">Партий по этому фильтру пока нет.</p>
    <div v-if="display === 'table' && (rows.length || (!syncing && !syncError))" class="full-table">
      <CrmDataTable coll="production" :rows="rows" empty="Партий нет." />
    </div>
  </section>
</template>

<style scoped>
.batch-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(min(100%, 250px), 1fr)); gap: 12px; }
.batch header { display: flex; align-items: start; justify-content: space-between; gap: 8px; }
.batch .actionbar { align-items: center; }
.full-table { margin-top: 16px; }
.full-table summary { cursor: pointer; font-weight: 650; }
.full-table .table-wrap { margin-top: 12px; }
</style>
