<script setup>
import { computed, ref } from 'vue';
import { crmApi } from '@/api/crmClient';
import { useDbStore } from '@/stores/db';
import { usePermissions } from '@/composables/usePermissions';
import { catalogPrice, rawCatalog, stockUnit } from '@/data/stockCatalog';
import { SUPPLIER_TYPE } from '@/data/clientDesk';
import CrmSelectField from '@/components/CrmSelectField.vue';

const emit = defineEmits(['receive']);
const db = useDbStore();
const { canEdit, canSeeFarm } = usePermissions();
const orders = computed(() => (db.data.purchaseOrders || []).filter((row) => {
  const supplier = db.farmById(row.farmId);
  return supplier && canSeeFarm(supplier);
}));
const suppliers = computed(() => db.farms.filter((row) => row.type === SUPPLIER_TYPE && canSeeFarm(row))
  .map((row) => ({ value: row.id, label: row.shortName || row.name })));
const products = computed(() => rawCatalog(db.skus).map((sku) => ({ value: sku.id, label: sku.name })));
const draft = ref(null);
const busy = ref(false);
const error = ref('');
const progress = ref({});
const requirements = ref(null);
const selected = ref([]);
async function calculate() {
  error.value = '';
  busy.value = true;
  try {
    await db.pushCrmState();
    requirements.value = await crmApi.materialRequirements();
    selected.value = requirements.value.items.filter((row) => Number(row.shortage) > 0).map((row) => row.skuId);
  } catch (cause) {
    error.value = cause.message;
  } finally { busy.value = false; }
}
function useShortages() {
  const items = requirements.value.items.filter((row) => selected.value.includes(row.skuId));
  if (!items.length) return;
  edit();
  draft.value.items = items.map((row) => ({ ...blank(), skuId: row.skuId, qty: row.shortage, price: catalogPrice(db.skuById(row.skuId)) }));
}
let lineKey = 0;
const blank = () => ({ key: ++lineKey, skuId: '', qty: '', price: '' });
function edit(order) {
  error.value = '';
  draft.value = order ? { ...order, items: order.items.map((row) => ({ ...row, key: ++lineKey })) } : {
    id: db.uid('PO'), number: 'ЗП-' + Date.now().toString(36).toUpperCase(),
    farmId: '', date: new Date().toISOString().slice(0, 10), expectedDate: '', status: 'Черновик', items: [blank()],
  };
}
async function save() {
  const payload = { ...draft.value, items: draft.value.items.map(({ skuId, qty, price }) => ({ skuId, qty, price })) };
  busy.value = true;
  error.value = '';
  try {
    await db.importCollection('purchaseOrders', [payload], 'merge', true, true);
    draft.value = null;
  } catch (cause) {
    error.value = cause.message;
  } finally { busy.value = false; }
}
async function received(order, openReceipt = false) {
  busy.value = true;
  error.value = '';
  try {
    const accepted = await crmApi.purchaseReceived(order.id);
    progress.value = { ...progress.value, [order.id]: accepted };
    if (!openReceipt) return;
    const items = order.items.map((line) => ({
      ...line, qty: Math.round((Number(line.qty) - Number(accepted[line.skuId] || 0)) * 10000) / 10000,
    })).filter((line) => line.qty > 0);
    if (!items.length) { error.value = 'Закупка полностью принята.'; return; }
    emit('receive', { kind: 'supply', purchaseOrderId: order.id, farmId: order.farmId,
      base: 'Закупка № ' + order.number, items });
  } catch (cause) {
    error.value = cause.message;
  } finally { busy.value = false; }
}
</script>

<template>
  <details class="panel purchases">
    <summary>Заказы поставщикам ({{ orders.length }})</summary>
    <p v-if="error" class="danger-text" role="alert">{{ error }}</p>
    <button v-if="canEdit('shipments') && !draft" type="button" class="btn slim" :disabled="busy" @click="edit()">Новая закупка</button>
    <button v-if="canEdit('shipments')" type="button" class="btn slim" :disabled="busy || Boolean(draft)"
      @click="calculate">Рассчитать потребность в сырье</button>
    <div v-if="requirements && !draft" class="purchase-order">
      <p v-if="!requirements.items.length">Нет производственных планов, по которым можно рассчитать сырьё.</p>
      <table v-else class="table">
        <thead><tr><th>В закупку</th><th>Сырьё</th><th>Нужно</th><th>На складе</th><th>Ожидается</th><th>Дефицит</th></tr></thead>
        <tbody>
          <tr v-for="row in requirements.items" :key="row.skuId">
            <td><input v-model="selected" type="checkbox" :value="row.skuId" :disabled="Number(row.shortage) <= 0"
              :aria-label="'Выбрать ' + row.name" /></td>
            <th scope="row">{{ row.name }} · {{ row.unit }}</th>
            <td>{{ row.required }}</td><td>{{ row.available }}</td><td>{{ row.incoming }}</td><td>{{ row.shortage }}</td>
          </tr>
        </tbody>
      </table>
      <details v-if="requirements.skipped.length">
        <summary>Планы, требующие уточнения ({{ requirements.skipped.length }})</summary>
        <ul><li v-for="plan in requirements.skipped" :key="plan.id">{{ plan.name }}. {{ plan.reason }}</li></ul>
      </details>
      <button v-if="selected.length" type="button" class="btn slim primary" @click="useShortages">Заполнить черновик закупки</button>
    </div>
    <form v-if="draft" class="purchase-form" @submit.prevent="save">
      <div class="formgrid">
        <label class="field">Номер<input v-model.trim="draft.number" class="input" required /></label>
        <CrmSelectField v-model="draft.farmId" label="Поставщик" :options="suppliers" searchable required />
        <label class="field">Дата заказа<input v-model="draft.date" type="date" class="input" required /></label>
        <label class="field">Ожидаемая поставка<input v-model="draft.expectedDate" type="date" class="input" /></label>
        <label class="field">Статус<select v-model="draft.status" class="select"><option>Черновик</option><option>Заказан</option></select></label>
      </div>
      <div v-for="line in draft.items" :key="line.key" class="purchase-line">
        <CrmSelectField v-model="line.skuId" label="Сырьё" :options="products" searchable required @change="line.price = catalogPrice(db.skuById($event))" />
        <label class="field">Количество {{ line.skuId ? '· ' + stockUnit(db.skuById(line.skuId)) : '' }}
          <input v-model="line.qty" type="number" min="0.0001" step="0.0001" class="input" required /></label>
        <label class="field">Цена за единицу, сом<input v-model="line.price" type="number" min="0" step="0.0001" class="input" required /></label>
        <button v-if="draft.items.length > 1" type="button" class="btn slim" @click="draft.items = draft.items.filter((row) => row.key !== line.key)">Убрать</button>
      </div>
      <div class="actionbar">
        <button type="button" class="btn slim" @click="draft.items.push(blank())">＋ Позиция</button>
        <button type="submit" class="btn slim primary" :disabled="busy">Сохранить</button>
        <button type="button" class="btn slim" :disabled="busy" @click="draft = null">Закрыть</button>
      </div>
    </form>
    <article v-for="order in orders" :key="order.id" class="purchase-order">
      <strong>{{ order.number }} · {{ db.farmById(order.farmId)?.name }}</strong>
      <p class="mini">{{ order.status }}<template v-if="order.expectedDate"> · поставка {{ order.expectedDate }}</template></p>
      <ul>
        <li v-for="line in order.items" :key="line.skuId">
          {{ line.name }} · {{ line.qty }} {{ stockUnit(db.skuById(line.skuId)) }}
          <span v-if="progress[order.id]"> · принято {{ progress[order.id][line.skuId] || 0 }}</span>
        </li>
      </ul>
      <div class="actionbar">
        <button v-if="canEdit('shipments')" type="button" class="btn slim" :disabled="busy" @click="edit(order)">Изменить</button>
        <button v-if="order.status === 'Заказан'" type="button" class="btn slim" :disabled="busy" @click="received(order)">Сверить приёмку</button>
        <button v-if="order.status === 'Заказан' && canEdit('shipments')" type="button" class="btn slim primary"
          :disabled="busy" @click="received(order, true)">Создать поступление</button>
      </div>
    </article>
  </details>
</template>

<style scoped>
.purchases { margin-bottom: 14px; }
summary { cursor: pointer; font-weight: 650; margin-bottom: 10px; }
.purchase-form, .purchase-order { border-top: 1px solid var(--border); padding-block: 12px; }
.purchase-line { display: grid; grid-template-columns: repeat(auto-fit, minmax(140px, 1fr)); gap: 8px; align-items: end; margin-block: 10px; }
</style>
