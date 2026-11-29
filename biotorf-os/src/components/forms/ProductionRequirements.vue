<script setup>
import { computed, watch } from 'vue';
import { previewProduction } from '@/api/manufacturingClient';

const props = defineProps({
  sku: { type: String, required: true },
  quantity: { type: [String, Number], default: '' },
  inputLot: { type: String, default: '' },
  hasRecipe: Boolean,
  disabled: Boolean,
});
const state = defineModel('state', { type: Object, required: true });
const number = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 });
const normalize = (value) => String(value ?? '').trim().replace(',', '.');
const formattedQty = (value) => number.format(Number(value));
const payload = computed(() => {
  const quantity = normalize(props.quantity);
  if (!props.hasRecipe || !props.sku || !Number.isSafeInteger(Number(quantity)) || Number(quantity) <= 0) return null;
  return { sku: props.sku, actualQty: quantity, ...(props.inputLot ? { inputLot: props.inputLot } : {}) };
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

</script>

<template>
  <fieldset class="requirements" :disabled="disabled">
    <legend>Потребность в сырье</legend>
    <p v-if="!hasRecipe" class="mini danger-text">У продукта не задана рецептура. Заполните её в карточке готового товара.</p>
    <p v-else-if="!payload" class="mini">Укажите количество готовой продукции для расчёта.</p>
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
.requirements-table { margin-top: 6px; }
</style>
