import { computed } from 'vue';
import { useUiStore } from '@/stores/ui';

const ROLES = {
  director: 'Генеральный директор',
  programmer: 'Программист',
  operations: 'Операционный руководитель',
  sales_head: 'Руководитель продаж',
  dispatcher: 'CRM-диспетчер',
  sales: 'Менеджер продаж',
  agronomist: 'Агроном',
  production: 'Производство',
  warehouse: 'Склад',
  logistics: 'Логистика',
  finance: 'Финансы',
  marketing: 'Маркетинг',
};

const EDIT_RULES = {
  crm: ['director', 'programmer', 'operations', 'sales_head', 'dispatcher', 'sales'],
  comms: ['director', 'programmer', 'operations', 'sales_head', 'dispatcher', 'sales', 'agronomist', 'marketing'],
  pipeline: ['director', 'programmer', 'sales_head', 'sales'],
  pilots: ['director', 'programmer', 'agronomist', 'sales_head'],
  knowledge: ['director', 'programmer', 'agronomist', 'sales_head', 'marketing'],
  social: ['director', 'programmer', 'marketing'],
  orders: ['director', 'programmer', 'operations', 'sales_head', 'sales', 'finance'],
  production: ['director', 'programmer', 'operations', 'production'],
  warehouse: ['director', 'programmer', 'operations', 'warehouse'],
  shipments: ['director', 'programmer', 'operations', 'logistics'],
  finance: ['director', 'programmer', 'finance'],
  tasks: Object.keys(ROLES),
};

const SALES_COLLECTIONS = ['farms', 'contacts', 'clientNotes', 'clientDocs', 'leads',
  'deals', 'journeys', 'quotes', 'orders', 'shipments', 'pilots'];
const CRM_SPECIALTY_COLLECTIONS = {
  sales_head: SALES_COLLECTIONS,
  sales: SALES_COLLECTIONS,
  dispatcher: ['farms', 'contacts', 'clientNotes', 'leads'],
  agronomist: ['pilots', 'applications', 'knowledge', 'media'],
  production: ['production'],
  warehouse: ['warehouse'],
  logistics: ['shipments', 'purchaseOrders'],
  finance: ['invoices', 'payments'],
  marketing: ['media', 'social', 'knowledge'],
};


export function usePermissions() {
  const ui = useUiStore();
  const canEdit = (section) => (EDIT_RULES[section] || []).includes(ui.role);
  const canEditCollection = (collection) => collection === 'logistics'
    ? canEdit('shipments')
    : ['director', 'programmer'].includes(ui.role) || (ui.role === 'operations' && !['invoices', 'payments'].includes(collection)) || (collection === 'tasks' && canEdit('tasks')) ||
      (CRM_SPECIALTY_COLLECTIONS[ui.role] || []).includes(collection);
  const canApprove = () => ['director', 'programmer', 'agronomist'].includes(ui.role);
  const canSeeFarm = (farm) => ui.role !== 'sales' || [ui.login, ui.name, 'Менеджер А']
    .filter(Boolean).includes(farm.owner);
  return { ROLES, canEdit, canEditCollection, canApprove, canSeeFarm };
}
