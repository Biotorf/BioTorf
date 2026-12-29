<script setup>
import { Bell, CalendarDays, RefreshCw, Settings } from 'lucide-vue-next';
import { computed, ref, useId } from 'vue';
import CrmSelectField from '@/components/CrmSelectField.vue';
import { useDbStore } from '@/stores/db';
import ThemeToggle from '@/components/ui/ThemeToggle.vue';
import { useNotifications } from '@/composables/useNotifications';
import { usePermissions } from '@/composables/usePermissions';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const db = useDbStore();
const { ROLES, canEditCollection } = usePermissions();
const refreshing = ref(false);
const refreshError = ref('');
const accessAreas = [
  ['Клиенты', 'farms'], ['Заявки', 'leads'], ['Сквозные продажи', 'journeys'],
  ['КП и заказы', 'orders'], ['Каталог', 'skus'], ['Производство', 'production'],
  ['Складской реестр', 'warehouse'], ['Отгрузки', 'shipments'], ['Закупки', 'purchaseOrders'],
  ['Счета и платежи', 'payments'], ['Задачи', 'tasks'],
];
const editableAreas = computed(() => accessAreas.filter(([, key]) => canEditCollection(key)).map(([label]) => label));
async function refreshApplication() {
  if (refreshing.value) return;
  refreshing.value = true;
  refreshError.value = '';
  try {
    await db.pushCrmState();
  } catch (error) {
    refreshError.value = 'Сначала сохраните изменения на сервере. ' + error.message;
    refreshing.value = false;
    return;
  }
  if ('serviceWorker' in navigator) {
    const registration = await navigator.serviceWorker.getRegistration().catch(() => null);
    await registration?.update().catch(() => {});
  }
  window.location.reload();
}
const currency = ref('KGS');
const currencyNames = { KGS: 'Кыргызский сом', USD: 'Доллар США', EUR: 'Евро',
  RUB: 'Российский рубль', KZT: 'Казахстанский тенге', UZS: 'Узбекский сум' };
const currencies = computed(() => db.optionsFor('currencies').map((code) => ({
  value: code, label: currencyNames[code] ? code + ' · ' + currencyNames[code] : code,
})));
const notifications = useNotifications();
const notificationCount = computed(() => notifications.value.reduce((sum, item) => sum + (item.count || 1), 0));
const settingsId = useId();
const notificationsId = useId();
const settingsPanel = ref(null);
const notificationsPanel = ref(null);

function go(view) {
  settingsPanel.value?.hidePopover();
  notificationsPanel.value?.hidePopover();
  ui.go(view);
}

function showToday() {
  ui.calAnchor = new Date();
  go('calendar');
}

function openNotification(item) {
  notificationsPanel.value?.hidePopover();
  item.open();
}
</script>

<template>
  <div class="workspace-tools">
    <button class="btn slim tool-icon" type="button" aria-label="Обновить приложение" title="Обновить приложение"
      :disabled="refreshing" @click="refreshApplication">
      <RefreshCw :size="17" aria-hidden="true" />
    </button>
    <button class="btn slim tool-icon" type="button" aria-label="Календарь на сегодня" title="Календарь на сегодня" @click="showToday">
      <CalendarDays :size="18" aria-hidden="true" />
    </button>
    <button class="btn slim tool-icon" type="button" aria-label="Уведомления" title="Уведомления"
      data-tour="notifications-trigger" :popovertarget="notificationsId">
      <Bell :size="18" aria-hidden="true" />
      <span v-if="notifications.length" class="notification-count" :aria-label="'Событий: ' + notificationCount">{{ Math.min(notificationCount, 99) }}</span>
    </button>
    <button class="btn slim tool-icon" type="button" aria-label="Настройки" title="Настройки"
      data-tour="settings-trigger" :popovertarget="settingsId">
      <Settings :size="18" aria-hidden="true" />
    </button>
  </div>

  <p v-if="refreshError" class="refresh-message note danger-text" role="alert">{{ refreshError }}</p>

  <section :id="notificationsId" ref="notificationsPanel" class="workspace-popover" popover aria-label="Уведомления">
    <h2>Уведомления</h2>
    <p v-if="!notifications.length" class="mini">Событий, требующих внимания, нет.</p>
    <ul v-else>
      <li v-for="(item, index) in notifications.slice(0, 8)" :key="index">
        <button type="button" class="notification-item" @click="openNotification(item)">
          <strong>{{ item.title }}</strong>
          <span class="mini">{{ item.meta }}</span>
        </button>
      </li>
    </ul>
    <button v-if="notifications.length > 8" type="button" class="btn slim ghost" @click="go('notifications')">
      Все уведомления · {{ notifications.length }}
    </button>
  </section>

  <section :id="settingsId" ref="settingsPanel" class="workspace-popover settings-popover" popover aria-label="Настройки">
    <h2>Настройки</h2>
    <div class="appearance">
      <h3>Внешний вид</h3>
      <ThemeToggle full />
    </div>
    <details class="currency-settings" @toggle="db.refreshListOptions().catch(() => {})">
      <summary>Справочник валют</summary>
      <CrmSelectField v-model="currency" label="Валюта" :options="currencies" list-key="currencies" searchable />
      <p class="mini">Валюта складского и финансового учёта — кыргызский сом.</p>
    </details>
    <details class="currency-settings">
      <summary>Права моей роли</summary>
      <p class="mini">{{ ROLES[ui.role] || 'Сотрудник' }}</p>
      <p class="mini">Можно редактировать: {{ editableAreas.join(', ') || 'Нет доступных реестров' }}.</p>
    </details>
    <div class="settings-links">
      <button type="button" class="btn slim ghost" @click="ui.openMyProfile(); settingsPanel?.hidePopover()">Мой профиль</button>
      <button v-if="['director', 'programmer', 'operations'].includes(ui.role)" type="button" class="btn slim ghost" @click="go('organization')">Настройки организации</button>
      <button v-if="['director', 'programmer', 'operations'].includes(ui.role)" type="button" class="btn slim ghost" @click="go('channels')">Каналы связи</button>
      <button v-if="['director', 'programmer'].includes(ui.role)" type="button" class="btn slim ghost" @click="go('employees')">Сотрудники и роли</button>
    </div>
  </section>
</template>

<style scoped>
.refresh-message { position: fixed; inset: 62px 12px auto auto; z-index: 20; max-width: min(390px, calc(100vw - 24px)); }
.workspace-tools { display: flex; gap: 5px; }
.tool-icon { display: inline-grid; place-items: center; position: relative; font-size: 17px; min-width: 35px; min-height: 35px; padding: 3px 7px; }
.notification-count { position: absolute; inset: -5px -5px auto auto; min-width: 17px; border-radius: 12px; background: var(--primary); color: var(--primary-ink); padding: 1px 3px; font-size: 10px; }
.workspace-popover { position: fixed; inset: 62px 14px auto auto; margin: 0; width: min(350px, calc(100vw - 28px)); max-height: calc(100dvh - 84px); overflow: auto; padding: 16px; border: 1px solid var(--border); border-radius: 12px; color: var(--ink); background: var(--panel); box-shadow: var(--elevation); }
.workspace-popover h2 { margin-bottom: 12px; }
.workspace-popover ul { margin: 0 0 8px; padding: 0; list-style: none; }
.notification-item { display: grid; width: 100%; gap: 2px; padding: 9px 5px; border: 0; border-bottom: 1px solid var(--border); background: transparent; color: var(--ink); text-align: start; }
.notification-item:hover { background: var(--surface-hover); }
.settings-popover { width: min(440px, calc(100vw - 28px)); }
.appearance h3 { margin-bottom: 6px; }
.currency-settings { margin-top: 12px; border-top: 1px solid var(--border); padding-top: 8px; }
.currency-settings summary { cursor: pointer; margin-bottom: 6px; }
.settings-links { display: grid; gap: 6px; margin-top: 12px; }
.settings-links button { text-align: start; }
</style>
