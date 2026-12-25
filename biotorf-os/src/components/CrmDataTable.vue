<script setup>
import { packageLabel, packLabel } from '@/data/stockCatalog';
import { computed, nextTick, ref, watch } from 'vue';
import { isLate, useDbStore } from '@/stores/db';
import { crmFields, crmFieldLabel, crmValue, crmDisplayValue, crmDictionaryKey, REF_FIELD, REF_KINDS, LOGISTICS_KINDS, FIELD_RU } from '@/data/crmFields';
import { usePermissions } from '@/composables/usePermissions';
import StatusPill from '@/components/ui/StatusPill.vue';

const props = defineProps({
  coll: { type: String, required: true },
  rows: { type: Array, required: true },
  columns: { type: Array, default: null },
  openRow: Function,
  empty: { type: String, default: 'Записей нет.' },
});
const db = useDbStore();
const { canEditCollection } = usePermissions();
const fields = computed(() => (props.columns || crmFields(props.coll, props.rows)).filter((key) => !['id', 'refId', 'refKind'].includes(key) && (Object.hasOwn(FIELD_RU, key) || key === 'sentVia')));
const dictionaryColumns = computed(() => {
  if (!canEditCollection(props.coll)) return {};
  return Object.fromEntries(fields.value.map((field) => [field, crmDictionaryKey(props.coll, field)])
    .filter(([, key]) => key && db.canAddListItem(key)));
});
const addition = ref(null);
const draft = ref('');
const input = ref(null);
const savingOption = ref(false);
const optionError = ref('');
const optionStatus = ref('');
watch(() => props.coll, () => {
  addition.value = null;
  optionStatus.value = '';
});

async function openAddition(field, event) {
  addition.value = { field, dictionary: dictionaryColumns.value[field], button: event.currentTarget };
  draft.value = '';
  optionError.value = '';
  optionStatus.value = '';
  await nextTick();
  input.value?.focus({ preventScroll: true });
  input.value?.scrollIntoView({ block: 'nearest' });
}

function closeAddition() {
  const button = addition.value?.button;
  addition.value = null;
  button?.focus();
}

async function saveOption() {
  const entry = addition.value;
  const label = draft.value.trim();
  if (!entry || !label || savingOption.value) return;
  savingOption.value = true;
  optionError.value = '';
  try {
    const value = await db.addListItem(entry.dictionary, label);
    if (addition.value === entry) {
      optionStatus.value = `«${value}» теперь доступно в списке «${crmFieldLabel(props.coll, entry.field)}».`;
      closeAddition();
    }
  } catch (error) {
    optionError.value = error.message || 'Не удалось сохранить значение в справочнике.';
  } finally {
    savingOption.value = false;
  }
}

function display(row, key) {
  const value = crmValue(props.coll, row, key);
  if (key === 'unit' && ['skus', 'orders', 'production', 'warehouse'].includes(props.coll))
    return crmDisplayValue(packageLabel(props.coll === 'skus' ? row : { ...db.skuById(row.sku), ...row }, value));
  if (key === 'pack') return packLabel(value) || '—';
  if (props.coll === 'logistics' && key === 'kind' && LOGISTICS_KINDS[value]) return LOGISTICS_KINDS[value];
  const target = REF_FIELD[key] || (key === 'refId' ? REF_KINDS[row.refKind] : null);
  const linked = target && db.data[target]?.find((item) => String(item.id) === String(value));
  if (linked) return linked.name || linked.title || linked.number || linked.num || '—';
  if (key === 'items' && Array.isArray(value)) {
    return value.map((item) => db.skuById(item.sku || item.skuId)?.name || item.name)
      .filter(Boolean).join(', ') || '—';
  }
  if (target && value) return '—';
  if (['date', 'due', 'next', 'planDate', 'createdAt', 'paidAt', 'receivedAt', 'expectedDate', 'startDate', 'endDate', 'nextCheck', 'paymentDue', 'expiry'].includes(key)) {
    const parts = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(value ?? ''));
    if (parts) return `${parts[3]}.${parts[2]}.${parts[1]}`;
    const stamp = /^\d{10}(?:\d{3})?$/.test(String(value ?? '')) ? Number(value) : null;
    if (stamp) return new Intl.DateTimeFormat('ru-RU', { timeZone: 'UTC' }).format(new Date(stamp < 1e12 ? stamp * 1000 : stamp));
  }
  return crmDisplayValue(value);
}
</script>

<template>
  <div>
    <form v-if="addition" class="dictionary-addition" @submit.prevent="saveOption" @keydown.esc.stop.prevent="!savingOption && closeAddition()">
      <label>{{ crmFieldLabel(coll, addition.field) }}
        <input v-model="draft" ref="input" class="input" type="text" maxlength="500" required :disabled="savingOption"
          :aria-label="`Новое значение · ${crmFieldLabel(coll, addition.field)}`" placeholder="Новое значение" />
      </label>
      <button class="btn primary slim" type="submit" :disabled="savingOption || !draft.trim()">{{ savingOption ? 'Сохраняем…' : 'Добавить' }}</button>
      <button class="btn ghost slim" type="button" :disabled="savingOption" @click="closeAddition">Отмена</button>
      <p v-if="optionError" class="danger-text" role="alert">{{ optionError }}</p>
    </form>
    <p v-if="optionStatus" class="dictionary-status mini" role="status">{{ optionStatus }}</p>
    <div class="table-wrap crm-table-scroll" tabindex="0" aria-label="Таблица записей">
      <table class="table">
        <thead>
          <tr>
            <th v-for="key in fields" :key="key" scope="col">
              {{ crmFieldLabel(coll, key) }}
              <button v-if="dictionaryColumns[key]" class="btn slim dictionary-plus" type="button"
                :aria-label="`Добавить значение · ${crmFieldLabel(coll, key)}`" :aria-expanded="addition?.field === key"
                :disabled="savingOption" @click="openAddition(key, $event)">＋</button>
            </th>
            <th v-if="$slots.actions" scope="col">Действия</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="row in rows" :key="row.id" :class="{ clickrow: openRow }" :tabindex="openRow ? 0 : undefined"
            @click="openRow?.(row)" @keydown.enter.self="openRow?.(row)">
            <td v-for="key in fields" :key="key">
              <slot :name="key" :row="row" :value="display(row, key)">
                <StatusPill v-if="key === 'status' && row.status" :status="coll === 'quotes' && row.status === 'Отправлено' ? (row.sentVia ? (row.deliveryPending ? 'В очереди · ' : 'Отправлено · ') + row.sentVia : 'КП отправлено') : crmDisplayValue(row.status)" />
                <ul v-else-if="key === 'items' && Array.isArray(row.items) && row.items.length" class="items">
                  <li v-for="(item, index) in row.items" :key="index">
                    <template v-if="item && typeof item === 'object'">
                      <strong>{{ item.name || db.data.skus.find((sku) => sku.id === (item.sku || item.skuId))?.name || 'Товар' }}</strong>
                      <span v-if="packLabel(item.pack)"> · {{ packLabel(item.pack) }}</span>
                      <span v-if="item.packs != null || item.qty != null"> · {{ item.packs ?? item.qty }} {{ packageLabel({ ...db.skuById(item.sku || item.skuId), ...item }, item.unit) }}</span>
                      <span v-if="item.sum != null || item.amount != null"> · {{ item.sum ?? item.amount }} сом</span>
                    </template>
                    <span v-else>{{ crmDisplayValue(item) }}</span>
                  </li>
                </ul>
                <span v-else class="field-value" :class="{ 'danger-text': key === 'due' && isLate(row.due) &&
                  ((coll === 'invoices' && !row.paid) || (coll === 'tasks' && !['Выполнена', 'Отменена'].includes(row.status))) }">{{ display(row, key) }}</span>
              </slot>
            </td>
            <td v-if="$slots.actions"><div class="row-actions"><slot name="actions" :row="row" /></div></td>
          </tr>
          <tr v-if="!rows.length"><td :colspan="fields.length + ($slots.actions ? 1 : 0)" class="empty">{{ empty }}</td></tr>
        </tbody>
      </table>
    </div>
  </div>
</template>

<style scoped>
.crm-table-scroll { max-width: 100%; overflow: auto; }
th { white-space: nowrap; }
.dictionary-plus { margin-inline-start: 3px; padding: 0 4px; min-height: 24px; line-height: 1; }
.dictionary-addition { display: flex; align-items: end; gap: 8px; flex-wrap: wrap; margin: 0 0 10px; }
.dictionary-addition label { display: grid; gap: 4px; }
.dictionary-addition p { flex-basis: 100%; margin: 0; }
.dictionary-status { margin: 0 0 8px; }
.field-value { display: block; width: max-content; max-width: 28rem; white-space: pre-wrap; overflow-wrap: anywhere; }
.row-actions { display: flex; gap: 4px; flex-wrap: wrap; min-width: 7rem; }
.items { margin: 0; padding-inline-start: 1.25rem; min-width: 13rem; }
.items span { display: block; white-space: pre-wrap; overflow-wrap: anywhere; }
</style>
