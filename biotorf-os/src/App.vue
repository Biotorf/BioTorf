<script setup>
import { computed, nextTick, provide, ref, defineAsyncComponent, markRaw, onMounted, onBeforeUnmount, watch } from 'vue';
import { useUiStore } from '@/stores/ui';
import { useDbStore } from '@/stores/db';
import AppSidebar from '@/components/layout/AppSidebar.vue';
import AppTopbar from '@/components/layout/AppTopbar.vue';
import GuidedTraining from '@/components/onboarding/GuidedTraining.vue';
import AppModal from '@/components/ui/AppModal.vue';
import SessionCountdown from '@/components/auth/SessionCountdown.vue';
import AuthGate from '@/components/auth/AuthGate.vue';
import { apiState } from '@/api/commsClient';
import { applySession, authState, checkAuthRequired, isAuthed, logout, sessionExpiresAt } from '@/api/authClient';

const ui = useUiStore();
const db = useDbStore();
const authChecked = ref(false);
const trainingOpen = ref(false);
provide('trainingActive', trainingOpen);
let trainingTrigger;

function startTraining(event) {
  trainingTrigger = event.currentTarget;
  if (ui.modal) ui.closeModal();
  trainingOpen.value = true;
}

async function closeTraining() {
  trainingOpen.value = false;
  await nextTick();
  trainingTrigger?.focus({ preventScroll: true });
}
const pending = computed(() => authState.user?.role === 'pending');

const sessionDialog = ref(null);
const expiredNotice = ref(false);
const clock = ref(Date.now());
const networkOnline = ref(navigator.onLine);
const serverResponding = computed(() => networkOnline.value && apiState.online);
const expiresAt = computed(() => sessionExpiresAt());
const secondsLeft = computed(() => expiresAt.value === null ? null
  : Math.max(0, Math.ceil((expiresAt.value - clock.value) / 1000)));
let sessionTimer;

function updateSessionClock() {
  clock.value = Date.now();
  if (secondsLeft.value === 0 && authState.token) sessionExpired();
}

function networkChanged() {
  networkOnline.value = navigator.onLine;
  if (networkOnline.value) reconnectOnReturn();
}

watch(sessionDialog, (dialog) => {
  if (dialog && !dialog.open) dialog.showModal();
}, { flush: 'post' });

function dismissSessionNotice() {
  expiredNotice.value = false;
  nextTick(() => document.getElementById('auth-user')?.focus());
}

const connecting = ref(true);
const restartingAfterLogin = ref(false);
let loginReloadTimer;
const connectionError = ref(false);
const hasConnected = ref(false);
let retryTimer;
let connectionAttempt;
let mounted = false;

function scheduleRetry(delay) {
  clearTimeout(retryTimer);
  if (mounted) retryTimer = setTimeout(() => connect(), delay);
}

function connect() {
  if (restartingAfterLogin.value) return;
  if (connectionAttempt) return connectionAttempt;
  clearTimeout(retryTimer);
  connectionAttempt = Promise.resolve().then(async () => {
    try {
      if (!authChecked.value) await checkAuthRequired();
      authChecked.value = true;
      if (!isAuthed() || pending.value) return;
      const token = authState.token;
      for (let attempt = 0; attempt < 3 && mounted; attempt += 1) {
        try {
          const synced = await db.pullCrmState({ forceHealth: true, rejectUnauthorized: true });
          if (token !== authState.token) return;
          if (synced) {
            hasConnected.value = true;
            connectionError.value = false;
            return;
          }
        } catch (error) {
          if (error.status === 401) {
            if (token === authState.token) sessionExpired();
            return;
          }
          throw error;
        }
        if (attempt < 2) await new Promise((resolve) => setTimeout(resolve, (attempt + 1) * 1000));
      }
      if (mounted) {
        connectionError.value = true;
        scheduleRetry(15000);
      }
    } finally {
      connecting.value = false;
      connectionAttempt = null;
    }
  });
  return connectionAttempt;
}

function reconnectOnReturn() {
  updateSessionClock();
  if (!document.hidden && isAuthed() && !pending.value) void connect();
}

onMounted(() => {
  mounted = true;
  if (authState.user) ui.applySession(authState.user);
  updateSessionClock();
  sessionTimer = window.setInterval(updateSessionClock, 1000);
  void connect();
  window.addEventListener('focus', reconnectOnReturn);
  window.addEventListener('online', networkChanged);
  window.addEventListener('offline', networkChanged);
  window.addEventListener('biotorf-session-expired', sessionExpired);
  document.addEventListener('visibilitychange', reconnectOnReturn);
});
onBeforeUnmount(() => {
  mounted = false;
  clearTimeout(retryTimer);
  clearTimeout(loginReloadTimer);
  window.removeEventListener('focus', reconnectOnReturn);
  window.removeEventListener('online', networkChanged);
  window.removeEventListener('offline', networkChanged);
  window.removeEventListener('biotorf-session-expired', sessionExpired);
  clearInterval(sessionTimer);
  document.removeEventListener('visibilitychange', reconnectOnReturn);
});

function onSession(session, { interactiveLogin = false } = {}) {
  applySession(session);
  expiredNotice.value = false;
  updateSessionClock();
  ui.applySession(authState.user);
  authChecked.value = true;
  if (pending.value) {
    ui.openMyProfile();
  } else if (interactiveLogin && authState.token) {
    const token = authState.token;
    restartingAfterLogin.value = true;
    clearTimeout(retryTimer);
    clearTimeout(loginReloadTimer);
    // Let the browser render the loading screen before restarting the app.
    loginReloadTimer = window.setTimeout(() => {
      if (mounted && authState.token === token) window.location.reload();
    }, 140);
  } else {
    connecting.value = true;
    if (connectionAttempt) void connectionAttempt.then(() => connect());
    else void connect();
  }
}

function sessionExpired() {
  if (!authState.token) return;
  expiredNotice.value = true;
  authState.required = true;
  endSession();
}

function endSession() {
  clearTimeout(retryTimer);
  clearTimeout(loginReloadTimer);
  restartingAfterLogin.value = false;
  connecting.value = false;
  connectionError.value = false;
  hasConnected.value = false;
  trainingOpen.value = false;
  logout();
  ui.clearSession();
  ui.closeModal();
  authChecked.value = true;
}

// навигация кнопкой «назад/вперёд» браузера тоже меняет раздел
function onHashChange() {
  const v = (location.hash || '').replace(/^#\/?/, '').split('?')[0];
  if (v && views[v] && ui.view !== v) {
    ui.view = v;
    ui.search = '';
    ui.filter = 'Все';
  }
}
onMounted(() => window.addEventListener('hashchange', onHashChange));
onBeforeUnmount(() => window.removeEventListener('hashchange', onHashChange));

const views = {
  automation: markRaw(defineAsyncComponent(() => import('@/views/AutomationView.vue'))),
  profile: markRaw(defineAsyncComponent(() => import('@/views/ProfileView.vue'))),
  dashboard: markRaw(defineAsyncComponent(() => import('@/views/DashboardView.vue'))),
  registry: markRaw(defineAsyncComponent(() => import('@/views/RegistryView.vue'))),
  crm: markRaw(defineAsyncComponent(() => import('@/views/CrmView.vue'))),
  comms: markRaw(defineAsyncComponent(() => import('@/views/CommsView.vue'))),
  pipeline: markRaw(defineAsyncComponent(() => import('@/views/PipelineView.vue'))),
  pilots: markRaw(defineAsyncComponent(() => import('@/views/PilotsView.vue'))),
  knowledge: markRaw(defineAsyncComponent(() => import('@/views/KnowledgeView.vue'))),
  social: markRaw(defineAsyncComponent(() => import('@/views/SocialView.vue'))),
  products: markRaw(defineAsyncComponent(() => import('@/views/ProductsView.vue'))),
  orders: markRaw(defineAsyncComponent(() => import('@/views/OrdersView.vue'))),
  production: markRaw(defineAsyncComponent(() => import('@/views/ProductionView.vue'))),
  warehouse: markRaw(defineAsyncComponent(() => import('@/views/WarehouseView.vue'))),
  shipments: markRaw(defineAsyncComponent(() => import('@/views/ShipmentsView.vue'))),
  finance: markRaw(defineAsyncComponent(() => import('@/views/FinanceView.vue'))),
  tasks: markRaw(defineAsyncComponent(() => import('@/views/TasksView.vue'))),
  analytics: markRaw(defineAsyncComponent(() => import('@/views/AnalyticsView.vue'))),
  journey: markRaw(defineAsyncComponent(() => import('@/views/JourneyView.vue'))),
  calendar: markRaw(defineAsyncComponent(() => import('@/views/CalendarView.vue'))),
  media: markRaw(defineAsyncComponent(() => import('@/views/MediaView.vue'))),
  notifications: markRaw(defineAsyncComponent(() => import('@/views/NotificationsView.vue'))),
  employees: markRaw(defineAsyncComponent(() => import('@/views/EmployeesView.vue'))),
  organization: markRaw(defineAsyncComponent(() => import('@/views/OrganizationView.vue'))),
  channels: markRaw(defineAsyncComponent(() => import('@/views/ChannelsView.vue'))),
};

const currentView = computed(() => views[ui.view] || views.dashboard);
</script>

<template>
  <!-- пока сервер требует токен, а сессии нет — только экран входа/регистрации -->
  <AuthGate v-if="authChecked && authState.required && !isAuthed()" @session="onSession" />
  <div v-else-if="!authChecked || connecting || restartingAfterLogin" class="boot" role="status">Загрузка CRM…</div>
  <main v-else-if="pending" class="pending">
    <section class="panel pending-box">
      <h1>Ожидается подтверждение доступа</h1>
      <p>Генеральный директор должен назначить вам рабочую роль. Пока можно заполнить свой профиль.</p>
      <p><SessionCountdown :seconds="secondsLeft" :ends-at="expiresAt" /></p>
      <button class="btn primary" @click="ui.openMyProfile()">Мой профиль</button>
      <button class="btn ghost" @click="endSession">Выйти</button>
    </section>
    <AppModal />
  </main>
  <div v-else class="shell" :inert="trainingOpen">
    <AppSidebar :server-responding="serverResponding" />
    <main class="main">
      <AppTopbar :server-responding="serverResponding" :session-seconds="secondsLeft" :session-ends-at="expiresAt" @start-training="startTraining" />
      <div class="content">
        <p v-if="authState.user?.workspaceMode === 'tester'" class="note" role="status">Тестовая база. Данные могут сброситься при перезапуске тестового сервера.</p>
        <p v-if="connectionError" class="note" role="status">
          Сервер временно недоступен. CRM восстанавливает подключение автоматически.
          <button type="button" class="btn slim" @click="connect">Повторить сейчас</button>
        </p>
        <p v-else-if="hasConnected && !serverResponding" class="note danger-text" role="status">
          Сервер не отвечает. Новые записи могут сохраниться только в этом браузере и пока не будут доступны коллегам.
          <button type="button" class="btn slim" @click="connect">Подключиться снова</button>
        </p>
        <Suspense v-if="hasConnected">
          <component :is="currentView" />
          <template #fallback>
            <div class="empty">Загрузка раздела…</div>
          </template>

        </Suspense>
      </div>
    </main>
    <AppModal />
    <GuidedTraining v-if="trainingOpen" @close="closeTraining" />
  </div>
  <dialog v-if="expiredNotice" ref="sessionDialog" class="session-dialog panel" aria-labelledby="expired-session-title"
    @cancel.prevent="dismissSessionNotice">
    <h2 id="expired-session-title">Сессия завершена</h2>
    <p>Войдите в аккаунт снова, чтобы продолжить работу в CRM.</p>
    <button class="btn primary" type="button" autofocus @click="dismissSessionNotice">Перейти ко входу</button>
  </dialog>
</template>

<style scoped>
.session-dialog { width: min(420px, calc(100vw - 32px)); padding: 24px; }
.session-dialog h2 { margin-top: 0; }
.session-dialog p { margin-block: 12px 20px; }
.session-dialog::backdrop { background: rgb(0 0 0 / 48%); }
.boot{min-height:100vh;display:grid;place-items:center;color:#729e8e;font-size:13px}
.pending{min-height:100vh;display:grid;place-items:center;padding:20px}
.pending-box{max-width:480px;padding:24px}
.pending-box .btn{margin-inline-end:8px}
</style>
