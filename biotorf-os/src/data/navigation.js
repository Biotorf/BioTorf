export const navigationGroups = {
  journey: {
    label: 'Продажи',
    views: [['journey', 'Маршруты'], ['pipeline', 'Воронка'], ['orders', 'Заказы'], ['finance', 'Финансы']],
  },
  warehouse: {
    label: 'Склад и производство',
    views: [['warehouse', 'Склад'], ['shipments', 'Поставки и отгрузки'], ['production', 'Производство'], ['products', 'Каталог']],
  },
  tasks: {
    label: 'Задачи',
    views: [['tasks', 'Задачи'], ['calendar', 'Календарь'], ['automation', 'Автоматизация']],
  },
};

export function navigationGroup(view) {
  return Object.keys(navigationGroups).find((key) => navigationGroups[key].views.some(([page]) => page === view));
}
