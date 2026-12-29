<script setup>
import { catalogPrice } from '@/data/stockCatalog';
import { inventoryApi } from '@/api/inventoryClient';
import InvoicePrintButton from '@/components/InvoicePrintButton.vue';
import { FINISHED, isFinished, isPackaging, isStockFinished, RAW, rawCatalog, stockType, stockTypes, stockUnit } from '@/data/stockCatalog';
// Ручное заполнение таблиц CRM: добавление и редактирование записи прямо из UI.
// Поля выводятся по типовому набору для коллекции (или по ключам существующих
// записей). Сохранение идёт через db.importCollection(coll, [rec], 'merge') —
// тот же путь, что и CSV-импорт: сервер + локальный кэш.
import { ref, computed, watch, onMounted, nextTick, useId } from 'vue';
import CrmSelectField from '@/components/CrmSelectField.vue';
import ProductionRequirements from '@/components/forms/ProductionRequirements.vue';
import { usePermissions } from '@/composables/usePermissions';
import { useDbStore } from '@/stores/db';
import { useUiStore } from '@/stores/ui';
import { COLL_RU, crmDictionaryKey, crmFieldLabel, REF_FIELD, REF_KINDS, crmFields, crmTitle, crmValue, DEAL_STAGES, dealStage, statusOptions } from '@/data/crmFields';

import { REQUISITE_FIELDS } from '@/data/requisites';

const props = defineProps({
  recipeOnly: Boolean,
  requireServer: Boolean,
  coll: { type: String, required: true },     // farms, leads, deals…
  initialValues: { type: Object, default: () => ({}) },
  record: { type: Object, default: null },    // непусто — режим редактирования
  inline: Boolean,
  requisitesOnly: Boolean,
  allowReferenceCreate: { type: Boolean, default: true },
});
const emit = defineEmits(['close', 'saved', 'deleted']);

const db = useDbStore();
const ui = useUiStore();
const { canEditCollection, canSeeFarm } = usePermissions();
const modalId = useId();
const fieldId = (key) => `${modalId}-${key}`;
const heading = ref(null);

const NUM_FIELDS = new Set(['area', 'volumeL', 'amount', 'qty', 'price', 'stock', 'pack', 'reserved', 'total', 'version', 'plannedVolumeL', 'pasteKgPerL', 'plannedPasteKg', 'pasteUsedKg', 'powderUsedKg', 'actualQty', 'powderKgPerL', 'lossPct', 'plannedPowderKg']);
const BOOL_FIELDS = new Set(['paid', 'primary', 'received', 'public']);
const LONG_FIELDS = new Set(['notes', 'text', 'route', 'result', 'tags', 'caption']);

const requiredFields = {
  farms: ['name'], leads: ['name'], deals: ['title'], tasks: ['title'],
  contacts: ['farmId', 'name'], skus: ['name'], knowledge: ['title'],
  social: ['title'], payments: ['invoiceId', 'amount'], clientNotes: ['farmId', 'text'],
};
const boolOptions = [
  { value: 'true', label: 'Да' },
  { value: 'false', label: 'Нет' },
];
function boolValue(value) {
  return /^(1|true|да|yes)$/i.test(String(value).trim());
}

const unitOptions = ['шт.', 'упак.', 'л', 'кг', 'т'];
const skuOptions = computed(() => db.skus.filter(isFinished).map((sku) => ({ value: String(sku.id), label: crmTitle(sku), searchText: sku.cardNumber })));
const ENUM_FIELD = {
  type: () => Object.entries(stockTypes).map(([value, label]) => ({ value, label })),
  packageType: () => [{ value: 'canister', label: 'Канистра (кан.)' },
    { value: 'pack', label: 'Упаковка (уп.)' }, { value: 'piece', label: 'Штука (шт.)' }],
  category: () => [{ value: 'material', label: 'Материалы' }, { value: 'packaging', label: 'Тара и упаковка' }],
  inputLot: () => [...new Set(pasteBalances.value.map((row) => row.lot))],
  qcStatus: () => ['Ожидается', 'Пройден', 'Отклонён'],
  stage: () => props.coll === 'deals'
    ? [...new Set([...DEAL_STAGES, ...(db.data.deals || []).map((row) => dealStage(row.stage))].filter(Boolean))]
    : [...new Set([...(db.data.stages || []), ...(db.data.journeys || []).map((row) => row.stage)].filter(Boolean))],
  pilotStage: () => [...(db.data.pilotStages || [])],
  unit: () => unitOptions,
  product: () => db.skus.filter(isFinished).map((sku) => sku.name).filter(Boolean),
  priority: () => ['Низкий', 'Средний', 'Высокий', 'Критический'],
  consent: () => ['Нет', 'Да'],
  caseApproved: () => ['Нет', 'Да'],
  refKind: () => Object.entries(REF_KINDS).map(([value, coll]) => ({ value, label: COLL_RU[coll] })),
  status: () => statusOptions(props.coll, db.data[props.coll] || [], props.coll === 'pilots' ? db.data.pilotStages : []),
};
function listKeyFor(key) {
  if (props.coll === 'skus' && ['unit', 'category'].includes(key)) return undefined;
  if (referenceTable(key)) return undefined;
  return crmDictionaryKey(props.coll, key);
}
function referenceTable(key) {
  if (Object.hasOwn(REF_FIELD, key)) return REF_FIELD[key];
  if (key === 'refId' && Object.hasOwn(REF_KINDS, form.value.refKind)) return REF_KINDS[form.value.refKind];
  return null;
}
function referenceRows(key) {
  const coll = referenceTable(key);
  const candidates = db.data[coll] || [];
  const rows = coll === 'skus' && props.coll !== 'warehouse' ? candidates.filter(props.coll === 'production' ? isStockFinished : isFinished) : candidates;
  return rows.filter((row) => {
    const farm = coll === 'farms' ? row : (row.farmId && db.farmById(row.farmId));
    return !farm || canSeeFarm(farm);
  });
}
function isSelectField(key) {
  if (['type', 'category'].includes(key) && props.coll !== 'skus') return !!listKeyFor(key);
  return BOOL_FIELDS.has(key) || Object.hasOwn(ENUM_FIELD, key) || key === 'refId' || !!referenceTable(key) || !!listKeyFor(key);
}
function selectOptions(key) {
  if (BOOL_FIELDS.has(key)) return boolOptions;
  if (referenceTable(key)) {
    return referenceRows(key).map((r) => ({ value: String(r.id), label: crmTitle(r), searchText: r.cardNumber }));
  }
  const listKey = listKeyFor(key);
  if (props.coll === 'skus' && key === 'unit') {
    if (props.record?.id === 'PASTE') return [{ value: 'kg', label: 'кг' }];
    const pcs = { value: 'pcs', label: 'шт.' };
    return form.value.type === RAW ? [{ value: 'kg', label: 'кг' }, { value: 'l', label: 'л' }, pcs] : [pcs];
  }
  if (Object.hasOwn(ENUM_FIELD, key) && (!['type', 'category'].includes(key) || props.coll === 'skus')) {
    const base = ENUM_FIELD[key]();
    return listKey ? [...new Set([...base, ...db.optionsFor(listKey, props.coll, key)])] : base;
  }
  return listKey ? db.optionsFor(listKey, props.coll, key) : [];
}

function onChoiceChange(key) {
  if (key === 'refKind') form.value.refId = '';
  if (props.coll === 'skus' && key === 'type') form.value.unit = form.value.type === RAW ? '' : 'pcs';
  if (props.coll === 'production' && key === 'sku') {
    form.value.inputLot = '';
    form.value.pasteUsedKg = '';
  }
  if ((key === 'sku' || key === 'skuId') && form.value[key] && fields.value.includes('product')) {
    const sku = db.skus.find((row) => String(row.id) === form.value[key]);
    if (sku) form.value.product = sku.name;
  }
}
function fieldLabel(key) {
  if (props.coll === 'production' && key === 'inputLot') return 'Партия пасты (необязательно)';
  if (props.coll === 'skus' && form.value.type === RAW && key === 'price') return 'Справочная цена';
  return crmFieldLabel(props.coll, key);
}

const linkedDraft = ref(null);
let referenceTrigger = null;
const linkedInitial = computed(() => linkedDraft.value?.coll === 'farms' ? {
  owner: ui.role === 'sales' ? (ui.login || ui.name || 'Менеджер А') : '',
} : { type: FINISHED, unit: 'pcs' });

function editRecipe() {
  if (!productionItem.value || !canEditCollection('skus')) return;
  referenceTrigger = document.activeElement;
  linkedDraft.value = { coll: 'skus', key: 'sku', record: productionItem.value, recipe: true };
}

function editSelectedClient() {
  const record = db.farms.find((row) => String(row.id) === form.value.farmId);
  if (!record || !canEditCollection('farms')) return;
  referenceTrigger = document.activeElement;
  linkedDraft.value = { coll: 'farms', key: 'farmId', record };
}
const invoiceClient = computed(() => props.coll === 'invoices' &&
  db.farms.some((row) => String(row.id) === form.value.farmId && canSeeFarm(row)));

function canCreateReference(coll) {
  return props.allowReferenceCreate && Boolean(coll) && canEditCollection(coll);
}

function createReference(coll, key, item = null) {
  if (canCreateReference(coll) && !linkedDraft.value) {
    referenceTrigger = document.activeElement;
    linkedDraft.value = { coll, key, item };
  }
}

async function closeReference() {
  linkedDraft.value = null;
  await nextTick();
  referenceTrigger?.focus();
  referenceTrigger = null;
}

function referenceSaved(record) {
  const target = linkedDraft.value;
  if (!target || !record?.id || target.recipe) return;
  if (target.item) {
    target.item.sku = String(record.id);
    selectSku(target.item);
  } else {
    form.value[target.key] = String(record.id);
    onChoiceChange(target.key);
  }
}

const isEdit = computed(() => !!props.record);

const requisites = REQUISITE_FIELDS.map(([key]) => key);
const fields = computed(() => props.requisitesOnly
  ? ['id', ...requisites]
  : crmFields(props.coll, [props.record || props.initialValues]));
const form = ref({});
const packUnit = ref('l');
function changePackUnit(next) {
  const value = Number(String(form.value.pack || '').replace(',', '.'));
  if (form.value.pack && Number.isFinite(value)) form.value.pack = String(next === 'ml' ? value * 1000 : value / 1000);
  packUnit.value = next;
}
const components = ref([]);
const pasteBalances = ref([]);
const productionPreview = ref({ loading: false, result: null, error: '' });
const componentOptions = computed(() => rawCatalog(db.skus).map((row) => ({
  value: row.id, label: `${row.name || row.id} · ${stockUnit(row)}`,
})));
const productionItem = computed(() => db.skus.find((row) => String(row.id) === form.value.sku));
const recipeProduction = computed(() => props.coll === 'production' && isStockFinished(productionItem.value));
const postedProduction = computed(() => Boolean(props.record?.stockEventId && !props.record?.stockReversed));
const plannedLiters = computed(() => {
  const count = Number(String(form.value.qty || '').replace(',', '.'));
  const pack = Number(productionItem.value?.pack);
  return count > 0 && pack > 0 ? Math.round(count * pack * 1000) / 1000 : '';
});
const hasRecipe = computed(() => Boolean(productionItem.value?.components?.length));
const recipeIncludesPaste = computed(() => productionItem.value?.components?.some((row) => row.sku === 'PASTE'));
const showExtraFields = ref(false);
const coreFields = {
  skus: ['name', 'type', 'category', 'unit', 'line', 'packageType', 'pack', 'price', 'notes'],
  production: ['date', 'sku', 'lot', 'qty', 'plannedVolumeL', 'status',
    'inputLot', 'actualQty', 'qcStatus'],
};
const visibleFields = computed(() => props.recipeOnly ? [] : fields.value.filter((key) => key !== 'id' &&
  !(props.coll === 'tasks' && (['refKind', 'refId'].includes(key) || (key === 'owner' && !['director', 'programmer'].includes(ui.role)))) &&
  !['items', 'components', 'manualComponents', 'stockEventId', 'stockReversed', 'consumptionSnapshot', 'materialsCost', 'unitCost'].includes(key) &&
  (props.coll !== 'skus' || !['id', 'stockType', 'recipe', 'recipeVersion', 'pasteKgPerL', 'powderKgPerL', 'lossPct', 'stock', 'createdAt'].includes(key)) &&
  (props.coll !== 'skus' || (form.value.type === RAW
    ? ['id', 'name', 'type', 'category', 'unit', 'price', 'notes'].includes(key)
    : !['category', 'unit'].includes(key))) &&
  (props.coll !== 'production' || (!['id', 'product', 'unit', 'recipeVersion', 'supplyId', 'powderUsedKg', 'pasteUsedKg', 'plannedPasteKg', 'plannedPowderKg'].includes(key) &&
    (recipeIncludesPaste.value || key !== 'inputLot'))) &&
  key !== 'cardNumber' && (!props.requisitesOnly || key !== 'id') &&
  (!coreFields[props.coll] || showExtraFields.value || coreFields[props.coll].includes(key) ||
    (props.coll === 'production' && ['powderUsedKg', 'plannedPowderKg'].includes(key) && props.record?.[key] != null))));
const extraFieldsCount = computed(() => !props.recipeOnly && coreFields[props.coll] ?
  fields.value.filter((key) => !coreFields[props.coll].includes(key)).length : 0);
let initial = {};
const jsonFields = new Set(['history', 'qualification']);
const lineItems = ref([]);
const initialItems = ref('[]');
const itemKeys = new WeakMap();
let nextItemKey = 0;

function itemKey(item) {
  if (!itemKeys.has(item)) itemKeys.set(item, nextItemKey++);
  return itemKeys.get(item);
}

function addLine() {
  lineItems.value.push({ sku: '', name: '', packs: 1, unit: 'шт.', price: 0 });
}
function selectSku(item) {
  const sku = db.skus.find((row) => String(row.id) === String(item.sku));
  if (!sku) return;
  item.name = sku.name;
  item.price = catalogPrice(sku);
  item.pack = sku.pack ?? 1;
}
function buildItems() {
  return lineItems.value.map((item) => {
    const packs = Number(item.packs);
    const price = Number(item.price);
    if ((!item.sku && !item.name?.trim()) || !Number.isFinite(packs) || packs <= 0 || !Number.isFinite(price) || price < 0) {
      throw new Error('Укажите товар, положительное количество и цену для каждой позиции.');
    }
    const pack = Number(item.pack) || db.skuById(item.sku)?.pack || 1;
    return { ...item, packs, qty: packs, price, pack, liters: packs * pack, sum: packs * price };
  });
}
function isJsonField(key) {
  const value = crmValue(props.coll, props.record, key);
  return jsonFields.has(key) || (value != null && typeof value === 'object');
}
function initForm() {
  const f = {};
  for (const k of fields.value) {
    let v = k === 'date' && !props.record && !props.initialValues.date && ['production', 'invoices'].includes(props.coll)
      ? new Intl.DateTimeFormat('sv-SE', { timeZone: 'Asia/Bishkek' }).format(new Date())
      : crmValue(props.coll, props.record || props.initialValues, k);
    if (k === 'date' && props.coll === 'production' && v) {
      v = String(v).replace(' ', 'T').slice(0, 16);
      if (v.length === 10) v += 'T00:00';
    }
    f[k] = v == null || v === '' ? ''
      : BOOL_FIELDS.has(k) ? String(boolValue(v))
      : typeof v === 'object' ? JSON.stringify(v)
      : String(v);
  }
  if (props.coll === 'skus') {
    const product = props.record || props.initialValues;
    f.type = stockType(product);
    if (f.type !== RAW) f.unit = 'pcs';
    else if (props.record) f.unit = { 'кг': 'kg', 'л': 'l', 'шт.': 'pcs' }[stockUnit(product)];
    if (f.type === RAW) f.category = isPackaging(product) ? 'packaging' : 'material';
  }
  components.value = (props.record?.components || []).map((row) => ({ ...row }));
  const items = (props.record || props.initialValues).items;
  lineItems.value = Array.isArray(items) ? items.filter(Boolean).map((item) => ({
    ...item, sku: item.sku || item.skuId || '', packs: item.packs ?? item.qty ?? 1,
    price: item.price ?? 0, unit: item.unit || 'шт.',
  })) : [];
  initialItems.value = JSON.stringify(lineItems.value);
  initial = f;
  if (props.coll === 'tasks' && !props.record && !['director', 'programmer'].includes(ui.role)) f.owner = ui.login || ui.name;
  packUnit.value = props.coll === 'skus' && Number(f.pack) > 0 && Number(f.pack) < 1 ? 'ml' : 'l';
  if (packUnit.value === 'ml') f.pack = String(Number(f.pack) * 1000);
  form.value = { ...f };
}
watch(fields, initForm, { immediate: true });

const busy = ref(false);
const error = ref('');
const pendingOptions = ref(new Set());
const addingBusy = computed(() => pendingOptions.value.size > 0);

function setDictionaryBusy(key, saving) {
  if (saving) pendingOptions.value.add(key);
  else pendingOptions.value.delete(key);
}

onMounted(() => {
  if (props.coll === 'production') {
    inventoryApi.list().then(({ balances }) => {
      pasteBalances.value = balances.filter((row) => row.sku === 'PASTE' && row.warehouseType === RAW && Number(row.available) > 0);
    }).catch(() => {});
  }
  if (props.inline) {
    heading.value?.focus({ preventScroll: true });
    heading.value?.scrollIntoView({ block: 'nearest' });
  }
});

async function save() {
  if (busy.value || addingBusy.value || linkedDraft.value) return;
  error.value = ''; busy.value = true;
  try {
    const rec = isEdit.value ? { id: props.record.id } : {};
    if (props.coll === 'production' && form.value.status === 'Завершено' && !form.value.lot?.trim() &&
        (!isEdit.value || form.value.status !== initial.status || form.value.lot !== initial.lot)) {
      throw new Error('Укажите номер партии готовой продукции.');
    }
    const suppliedId = form.value.id?.trim();
    if (!isEdit.value && suppliedId && (db.data[props.coll] || []).some((row) => String(row.id) === suppliedId)) {
      throw new Error('Запись с таким ID уже существует. Откройте её для редактирования.');
    }
    for (const key of props.requisitesOnly ? [] : (requiredFields[props.coll] || [])) {
      if ((!isEdit.value || form.value[key] !== initial[key]) && !form.value[key]?.trim()) {
        throw new Error(`Заполните поле «${fieldLabel(key)}»`);
      }
    }
    if (props.coll === 'tasks' && (!isEdit.value || form.value.refKind !== initial.refKind || form.value.refId !== initial.refId)) {
      if (!!form.value.refKind !== !!form.value.refId) throw new Error('Укажите тип связи и выберите связанную запись.');
    }
    if (recipeProduction.value && !postedProduction.value && form.value.status === 'Завершено') {
      if (!Number.isSafeInteger(Number(form.value.actualQty)) || Number(form.value.actualQty) <= 0) {
        throw new Error('Укажите фактический выпуск целым количеством штук.');
      }
      if (!hasRecipe.value) throw new Error('У продукта не задана рецептура.');
      if (productionPreview.value.result?.ready === false) {
        throw new Error('Сырья недостаточно для проведения. Проверьте потребность и остатки.');
      }
    }
    if (props.coll === 'production' && !recipeProduction.value && form.value.status === 'Завершено' &&
        props.record?.status !== 'Завершено') {
      throw new Error('Выберите готовый товар из каталога и заполните его рецептуру.');
    }
    for (const k of fields.value) {
      if (['items', 'components', 'manualComponents', 'stockEventId', 'stockReversed', 'consumptionSnapshot', 'materialsCost', 'unitCost'].includes(k) || (props.coll === 'production' && ['consumptionSnapshot', 'materialsCost', 'unitCost'].includes(k)) || (props.coll === 'skus' && k === 'stockType') || (k === 'stage' && props.coll === 'deals' && props.record?.journeyId)) continue;
      if (k === 'cardNumber' || (props.coll === 'production' && k === 'plannedVolumeL')) continue;
      let v = form.value[k];
      if (k === 'pack' && props.coll === 'skus') {
        if (v === '' && !isEdit.value) continue;
      } else if (k !== 'id' && (isEdit.value ? v === initial[k] : v === '')) continue;
      if (referenceTable(k) && v && !referenceRows(k).some((row) => String(row.id) === v)) {
        throw new Error(`Выберите существующую запись в поле «${fieldLabel(k)}»`);
      }
      if (v !== '' && NUM_FIELDS.has(k)) {
        v = Number(String(v).trim().replace(',', '.'));
        if (k === 'pack' && props.coll === 'skus' && packUnit.value === 'ml') v /= 1000;
        if (!Number.isFinite(v) || v < 0) throw new Error(`Введите неотрицательное число в поле «${fieldLabel(k)}»`);
        if (props.coll === 'payments' && k === 'amount' && v === 0) throw new Error('Сумма платежа должна быть больше нуля.');
      }
      if (v !== '' && BOOL_FIELDS.has(k)) v = boolValue(v);
      if (isJsonField(k)) {
        try {
          v = v === '' ? (['items', 'history'].includes(k) ? [] : null) : JSON.parse(v);
          if (['items', 'history'].includes(k) && !Array.isArray(v)) throw new Error();
        } catch {
          throw new Error(`Проверьте формат JSON в поле «${fieldLabel(k)}»`);
        }
      }
      rec[k] = v;
    }
    if (fields.value.includes('items') && (!isEdit.value || JSON.stringify(lineItems.value) !== initialItems.value)) {
      rec.items = buildItems();
      const total = rec.items.reduce((sum, item) => sum + item.sum, 0);
      if (props.coll === 'quotes') rec.total = total;
      if (props.coll === 'orders' && rec.amount == null) rec.amount = total;
    }
    if (props.coll === 'skus') {
      rec.type = form.value.type;
      rec.unit = form.value.type === RAW ? form.value.unit : 'pcs';
      if (form.value.type === RAW) rec.category = form.value.category;
      else if (props.recipeOnly) {
        rec.components = components.value;
        const signature = (rows) => JSON.stringify(rows.map(({ sku, qty }) =>
          [sku, Number(String(qty).replace(',', '.'))]).sort(([a], [b]) => a.localeCompare(b)));
        if (!props.record?.recipeVersion || signature(rec.components) !== signature(props.record?.components || [])) {
          rec.recipeVersion = db.uid('recipe');
        }
      }
    }
    if (props.coll === 'production' && (!isEdit.value || rec.qty != null || rec.sku != null)) {
      rec.plannedVolumeL = plannedLiters.value === '' ? null : plannedLiters.value;
    }
    if (recipeProduction.value && !postedProduction.value && form.value.status === 'Завершено') {
      if (props.record?.manualComponents?.length) rec.manualComponents = [];
      if (props.record?.pasteUsedKg) rec.pasteUsedKg = '';
    }
    if (props.record?._updatedAt) rec._expectedRev = props.record._updatedAt;
    const isInvoice = props.coll === 'invoices';
    const result = await db.importCollection(props.coll, [rec], 'merge', isInvoice, props.requireServer);
    if (isInvoice && db.serverOnline) await db.pullCrmState();
    emit('saved', result?.records?.[0] || rec);
    emit('close');
  } catch (e) {
    error.value = e.message || String(e);
  } finally {
    busy.value = false;
  }
}

async function removeRecord() {
  if (!props.record) return;
  const label = props.record.name || props.record.title || props.record.number || props.record.id;
  if (!confirm(`Удалить запись «${label}» из таблицы «${COLL_RU[props.coll] || props.coll}»? Это действие необратимо.`)) return;
  error.value = ''; busy.value = true;
  try {
    await db.deleteRow(props.coll, props.record.id);
    if (props.coll === 'invoices' && db.serverOnline) await db.pullCrmState();
    emit('deleted', props.record.id);
    emit('close');
  } catch (e) {
    error.value = e.message || String(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div :class="inline ? 'inline-wrap' : 'overlay'" @click.self="!inline && !busy && !addingBusy && !linkedDraft && emit('close')">
    <section :class="inline ? 'panel inline-editor' : 'modal'" :role="inline ? undefined : 'dialog'"
      :aria-modal="inline ? undefined : 'true'" :aria-labelledby="modalId">
      <div class="head">
        <h2 :id="modalId" ref="heading" tabindex="-1">{{ recipeOnly ? 'Рецептура · ' + record.name : requisitesOnly ? 'Редактировать реквизиты' : (isEdit ? 'Редактировать запись' : 'Новая запись') + ' · ' + (COLL_RU[coll] || coll) }}</h2>
        <button class="x" type="button" aria-label="Закрыть форму" :disabled="busy || addingBusy || !!linkedDraft" @click="emit('close')">✕</button>
      </div>
      <div class="body">
        <fieldset v-if="recipeOnly" class="items wide">
          <legend>Компоненты на одну готовую упаковку</legend>
          <p class="mini">Для пасты укажите кг на одну упаковку. Для тары и этикеток — количество в штуках.</p>
          <div v-for="(item, index) in components" :key="itemKey(item)" class="item">
            <CrmSelectField v-model="item.sku" label="Компонент" :options="componentOptions" searchable :create-collection="canCreateReference('skus') ? 'skus' : ''" :create-initial="{ type: RAW }" @busy-change="setDictionaryBusy(item, $event)" />
            <label>Расход на упаковку <input v-model="item.qty" class="input" inputmode="decimal" /></label>
            <button type="button" class="btn slim ghost" @click="components.splice(index, 1)">Убрать</button>
          </div>
          <button type="button" class="btn slim" @click="components.push({ sku: '', qty: '' })">＋ Компонент</button>
        </fieldset>
        <p v-if="recipeProduction" class="mini wide">При сохранении статуса «Завершено» расход сырья и приход готовой продукции проводятся вместе.</p>
        <fieldset v-if="fields.includes('items')" class="items wide">
          <legend>{{ fieldLabel('items') }}</legend>
          <div v-for="(item, index) in lineItems" :key="itemKey(item)" class="item">
            <CrmSelectField v-model="item.sku" :label="fieldLabel('sku')" :options="skuOptions" searchable
              placeholder="Без артикула" :disabled="busy || !!linkedDraft" :allow-create="canCreateReference('skus')"
              @change="selectSku(item)" @create-request="createReference('skus', 'items', item)" />
            <label>Название <input v-model="item.name" class="input" /></label>
            <label>Количество <input v-model="item.packs" class="input" type="number" min="0" step="any" /></label>
            <CrmSelectField v-model="item.unit" :label="fieldLabel('unit')" :options="unitOptions" list-key="unitPack"
              :disabled="busy || !!linkedDraft" @busy-change="setDictionaryBusy(item, $event)" />
            <label>Цена <input v-model="item.price" class="input" type="number" min="0" step="any" /></label>
            <button type="button" class="btn slim danger-text" :disabled="busy || addingBusy || !!linkedDraft"
              @click="lineItems.splice(index, 1)">Удалить позицию</button>
          </div>
          <button type="button" class="btn slim" :disabled="busy || !!linkedDraft" @click="addLine">＋ Позиция</button>
        </fieldset>
        <div v-for="k in visibleFields" :key="k" class="field" :class="{ wide: (LONG_FIELDS.has(k) || isJsonField(k)) }">
          <label class="fname" :for="fieldId(k)">{{ k === 'pack' && coll === 'skus' ? 'Фасовка' : fieldLabel(k) }}</label>
          <div v-if="k === 'pack' && coll === 'skus'" class="actionbar">
            <input :id="fieldId(k)" v-model="form.pack" class="input" type="number" step="any" min="0" />
            <select class="select" aria-label="Единица фасовки" :value="packUnit" @change="changePackUnit($event.target.value)">
              <option value="l">л</option><option value="ml">мл</option>
            </select>
          </div>
          <CrmSelectField v-else-if="isSelectField(k)" :id="fieldId(k)" v-model="form[k]" :label="fieldLabel(k)"
            hide-label searchable :always-search="coll === 'invoices' && k === 'farmId'"
            :allow-edit="k === 'farmId' && invoiceClient && canEditCollection('farms')"
            @edit-request="editSelectedClient" :placeholder="k === 'inputLot' ? 'Подобрать автоматически' : undefined" :options="selectOptions(k)" :list-key="listKeyFor(k)" :allow-create="canCreateReference(referenceTable(k))"
            :disabled="busy || !!linkedDraft || (k === 'stage' && coll === 'deals' && !!record?.journeyId) || (k === 'refId' && !referenceTable(k))"
            @change="onChoiceChange(k)" @create-request="createReference(referenceTable(k), k)" @busy-change="setDictionaryBusy(k, $event)" />
          <textarea v-else-if="LONG_FIELDS.has(k) || isJsonField(k)" :id="fieldId(k)" v-model="form[k]" rows="3"></textarea>
          <input v-else-if="coll === 'production' && k === 'plannedVolumeL'" :id="fieldId(k)" :value="plannedLiters" readonly class="input" />
          <input v-else :id="fieldId(k)" v-model="form[k]" :type="coll === 'production' && k === 'date' ? 'datetime-local' : ['date', 'due'].includes(k) ? 'date' : 'text'" :readonly="k === 'id' && isEdit" :placeholder="k === 'id' && !isEdit ? 'Можно оставить пустым' : undefined" :inputmode="NUM_FIELDS.has(k) ? 'decimal' : undefined" />
          <a v-if="k === 'farmId' && invoiceClient" class="mini"
            :href="'#/crm?client=' + encodeURIComponent(form.farmId)" target="_blank" rel="noopener">Открыть карточку клиента</a>
        </div>
        <button v-if="recipeProduction && !hasRecipe && canEditCollection('skus')" type="button" class="btn slim wide"
          :disabled="busy || !!linkedDraft" @click="editRecipe">Настроить рецептуру</button>
        <ProductionRequirements v-if="recipeProduction && !postedProduction" :key="form.sku"
          v-model:state="productionPreview" class="items wide" :sku="form.sku"
          :quantity="form.actualQty || form.qty" :has-recipe="hasRecipe"
          :input-lot="recipeIncludesPaste ? form.inputLot : ''" :disabled="busy" />
        <div v-if="extraFieldsCount" class="wide">
          <button type="button" class="btn slim ghost" :disabled="addingBusy || !!linkedDraft" :aria-expanded="showExtraFields" @click="showExtraFields = !showExtraFields">
            {{ showExtraFields ? 'Скрыть дополнительные поля' : 'Дополнительные поля' }}
          </button>
        </div>
        <CrmRowModal v-if="linkedDraft" inline class="wide linked-editor" :coll="linkedDraft.coll" :key="linkedDraft.record?.id || linkedDraft.coll" :record="linkedDraft.record"
          :initial-values="linkedInitial" :recipe-only="Boolean(linkedDraft.recipe)" :allow-reference-create="false" require-server @saved="referenceSaved" @close="closeReference" />
        <div v-if="error" class="err" role="alert">{{ error }}</div>
      </div>
      <div class="foot">
        <InvoicePrintButton v-if="coll === 'invoices' && record" :invoice="record" />
        <button v-if="isEdit && !requisitesOnly && !recipeOnly && !(coll === 'skus' && record.id === 'PASTE')" type="button" class="btn slim danger-text remove" :disabled="busy || addingBusy || !!linkedDraft" @click="removeRecord">🗑 Удалить запись</button>
        <button type="button" class="btn ghost slim" :disabled="busy || addingBusy || !!linkedDraft" @click="emit('close')">Отмена</button>
        <button type="button" class="btn primary slim" :disabled="busy || addingBusy || !!linkedDraft" @click="save">{{ busy ? 'Сохранение…' : recipeProduction && !postedProduction && form.status === 'Завершено' ? 'Произвести' : 'Сохранить' }}</button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.overlay { position: fixed; inset: 0; background: rgba(15, 25, 20, 0.45); display: grid; place-items: center; z-index: 60; }
.modal { width: min(640px, 94vw); max-height: 86vh; display: flex; flex-direction: column; background: #ffffff; border-radius: 12px; box-shadow: 0 18px 50px rgba(10, 30, 20, 0.35); overflow: hidden; }
.inline-wrap { min-width: 0; margin: 12px 0; }
.inline-editor { padding: 0; background: var(--panel, #ffffff); }
.linked-editor { margin: 6px 0; }
.linked-editor :deep(.inline-editor) { border-color: #8ab2a0; }
.head { display: flex; justify-content: space-between; align-items: center; padding: 14px 16px; border-bottom: 1px solid #e3ece7; font-size: 14px; }
.head h2 { margin: 0; font-size: 15px; }
.x { border: 0; background: none; cursor: pointer; font-size: 15px; color: #6c7f76; }
.body { padding: 14px 16px; display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px 14px; }
.modal > .body { overflow: auto; }
.field { display: flex; flex-direction: column; gap: 4px; min-width: 0; font-size: 12px; }
.fname { color: #5d7168; }
.field input, .field textarea { border: 1px solid #cfddd5; border-radius: 8px; padding: 7px 9px; font: inherit; background: #fbfdfc; }
.field textarea { resize: vertical; }
.wide { grid-column: 1 / -1; }
.items { min-width: 0; border: 1px solid #cfddd5; border-radius: 8px; }
.item { display: grid; grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); gap: 6px; align-items: end; margin-bottom: 8px; font-size: 12px; }
.item label { min-width: 0; }
.item label .input { width: 100%; }
.err { grid-column: 1 / -1; color: #c0392b; font-size: 12px; }
.foot { padding: 12px 16px; border-top: 1px solid #e3ece7; display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 8px; }
.remove { margin-right: auto; }
@media (max-width: 580px) {
  .body { grid-template-columns: minmax(0, 1fr); }
}
</style>
