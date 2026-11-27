<script setup>
import { computed, watch } from 'vue';
import CrmSelectField from '@/components/CrmSelectField.vue';
import { previewProduction } from '@/api/manufacturingClient';

const props = defineProps({
  sku: { type: String, required: true },
  quantity: { type: [String, Number], default: '' },
  pasteUsedKg: { type: [String, Number], default: '' },
  inputLot: { type: String, default: '' },
  options: { type: Array, required: true },
  hasRecipe: Boolean,
  disabled: Boolean,
});
const rows = defineModel({ type: Array, required: true });
const state = defineModel('state', { type: Object, required: true });
const manual = computed(() => !props.hasRecipe);
const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 });
const normalize = (value) => String(value ?? '').trim().replace(',', '.');
const formattedQty = (value) => number.format(Number(value));
const payload = computed(() => {
  const quantity = normalize(props.quantity);
  if (!props.sku || !Number.isSafeInteger(Number(quantity)) || Number(quantity) <= 0) return null;
  const pasteUsedKg = normalize(props.pasteUsedKg);
  const entries = manual.value ? rows.value.filter((row) => row.sku && Number(normalize(row.qty)) > 0)
    .map((row) => ({ sku: row.sku, qty: normalize(row.qty) })) : [];
  return {
    sku: props.sku,
    actualQty: quantity,
    ...(entries.length ? { manualComponents: entries } : {}),
    ...(props.inputLot ? { inputLot: props.inputLot } : {}),
    ...(pasteUsedKg ? { pasteUsedKg } : {}),
  };
});
watch(payload, (data, previous, onCleanup) => {
  const controller = new AbortController();
  state.value = { loading: Boolean(data), result: null, error: '' };
  if (!data) return;
  const retry = setTimeout(async () => {
    try {
      const result = await previewProduction(data, controller.signal);
      if (!controller.signal.aborted) state.value = { loading: false, result, error: '' };
    } catch (error) {
      if (!controller.signal.aborted) state.value = { loading: false, result: null, error: error.message };
    }
  }, 250);
  onCleanup(() => {
    clearTimeout(retry);
    controller.abort();
  });
}, { immediate: true });

const keys = new WeakMap();
let nextKey = 0;
function itemKey(item) {
  if (!keys.has(item)) keys.set(item, nextKey++);
  return keys.get(item);
}
</script>

<template>
  <fieldset class="requirements" :disabled="disabled">
    <legend>Потребность в сырье</legend>
    <template v-if="manual">
      <p class="mini">Рецептура для товара не задана. Укажите общий расход сырья на весь выпуск.</p>
      <div v-for="(item, index) in rows" :key="itemKey(item)" class="manual-row">
        <CrmSelectField v-model="item.sku" label="Компонент" :options="options" searchable />
        <label>Количество
          <input v-model="item.qty" class="input" inputmode="decimal" />
        </label>
        <button type="button" class="btn slim ghost" @click="rows.splice(index, 1)">Убрать</button>
      </div>
      <button type="button" class="btn slim" @click="rows.push({ sku: '', qty: '' })">＋ Компонент</button>
    </template>
    <p v-if="!payload" class="mini">Укажите количество готовой продукции для расчёта.</p>
    <p v-else-if="state.loading" class="mini" role="status">Проверяем склад сырья…</p>
    <p v-else-if="state.error" class="mini danger-text" role="status">{{ state.error }}</p>
    <template v-else-if="state.result?.components?.length">
      <div class="table-wrap requirements-table">
        <table class="table">
          <thead><tr><th>Компонент</th><th>Нужно</th><th>Доступно</th><th>Не хватает</th></tr></thead>
          <tbody>
            <tr v-for="row in state.result.components" :key="row.sku">
              <td>{{ row.name || row.sku }}</td>
              <td>{{ formattedQty(row.required) }} {{ row.unit }}</td>
              <td>{{ formattedQty(row.available) }} {{ row.unit }}</td>
              <td :class="{ 'danger-text': Number(row.shortage) > 0 }">{{ formattedQty(row.shortage) }} {{ row.unit }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <p v-if="state.result.ready" class="mini" role="status">По текущим остаткам сырья достаточно.</p>
      <p v-else class="mini danger-text" role="status">Сырья недостаточно для проведения.</p>
    </template>
  </fieldset>
</template>

<style scoped>
.requirements { display: grid; gap: 8px; min-width: 0; }
.requirements .btn { justify-self: start; }
.manual-row { display: grid; grid-template-columns: minmax(10rem, 2fr) minmax(6rem, 1fr) auto; gap: 8px; align-items: end; }
.requirements-table { margin-top: 6px; }
@media (max-width: 630px) { .manual-row { grid-template-columns: 1fr; } }
</style>
