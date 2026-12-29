export const RAW = 'RAW';
export const FINISHED = 'FINISHED';

export const RAW_WAREHOUSE = 'Склад сырья';
export const FINISHED_WAREHOUSE = 'Склад готовой продукции';

export const PASTE = { id: 'PASTE', name: 'Паста-концентрат', type: RAW, unit: 'kg' };
export const stockTypes = { [RAW]: 'Сырьё', [FINISHED]: 'Готовая продукция' };
export const warehouseNames = { [RAW]: RAW_WAREHOUSE, [FINISHED]: FINISHED_WAREHOUSE };

export function stockType(product) {
  if ([RAW, FINISHED].includes(product?.type)) return product.type;
  if (['raw', 'packaging'].includes(product?.stockType)) return RAW;
  return FINISHED;
}

export const isRaw = (product) => stockType(product) === RAW;
export const isStockFinished = (product) => !product?.archived && (
  product?.type === FINISHED || (!product?.type && product?.stockType === 'finished')
);
export const isFinished = isStockFinished;
export const isPackaging = (product) => product?.category
  ? product.category === 'packaging' : product?.stockType === 'packaging';
export const stockUnit = (product) => ['l', 'л'].includes(product?.unit) ? 'л' : ['kg', 'кг'].includes(product?.unit) || (
  !['pcs', 'шт', 'шт.'].includes(product?.unit) && product?.stockType === 'raw'
) ? 'кг' : 'шт.';

export const rawCatalog = (items = []) => {
  const rows = items.filter((item) => isRaw(item) && !item.archived);
  // PASTE remains a stable key for old recipes and stock movements. Keep it
  // selectable even before a company has saved its catalog card on the server.
  return rows.some((item) => String(item.id) === PASTE.id) ? rows : [PASTE, ...rows];
};

export function balanceWarehouseType(row) {
  if (Object.hasOwn(row, 'warehouseType')) return row.warehouseType;
  return Object.keys(warehouseNames).find((key) => warehouseNames[key] === row.warehouse);
}

export function packLabel(liters) {
  const size = Number(liters);
  if (!Number.isFinite(size) || size <= 0) return '';
  const format = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 });
  return size < 1 ? format.format(size * 1000) + ' мл' : format.format(size) + ' л';
}

export function catalogPrice(product) {
  const price = product?.price;
  return price != null && String(price).trim() !== '' && Number.isFinite(Number(price)) && Number(price) >= 0
    ? Number(price) : '';
}

export function packageLabel(product, unit = 'шт.') {
  if (!['шт.', 'шт', 'pcs', 'штук'].includes(unit)) return unit;
  if (product?.packageType === 'canister') return 'кан.';
  if (product?.packageType === 'pack') return 'уп.';
  if (product?.packageType === 'piece' || product?.type === RAW || ['raw', 'packaging'].includes(product?.stockType)) return unit;
  const description = [product?.line, product?.name, product?.product].filter(Boolean).join(' ');
  if (/(?:agro|агро)/iu.test(description)) return 'кан.';
  if (/(?:home|хоум|хом)/iu.test(description)) return 'уп.';
  return unit;
}
