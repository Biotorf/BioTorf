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

export const rawCatalog = (items) => [
  ...(items.some((item) => item.id === PASTE.id) ? [] : [PASTE]),
  ...items.filter((item) => isRaw(item) && !item.archived),
];

export function balanceWarehouseType(row) {
  if (Object.hasOwn(row, 'warehouseType')) return row.warehouseType;
  return Object.keys(warehouseNames).find((key) => warehouseNames[key] === row.warehouse);
}
