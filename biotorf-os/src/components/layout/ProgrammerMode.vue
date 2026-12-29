<script setup>
import { computed } from 'vue';
import { authState } from '@/api/authClient';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const programmer = computed(() => authState.user?.accountRole === 'programmer' || authState.user?.role === 'programmer');
const testing = computed(() => authState.user?.workspaceMode === 'tester');
const workspaceUrl = computed(() => {
  try {
    const url = new URL(authState.user?.workspaceUrl);
    const loopback = ['localhost', '127.0.0.1'].includes(url.hostname);
    if ((url.protocol === 'https:' || loopback && url.protocol === 'http:') &&
        url.origin !== window.location.origin) return url.href;
  } catch { /* The other workspace has not been configured. */ }
  return '';
});

function openTools() {
  ui.openModal('Инструменты тестера', () => import('@/components/layout/TesterTools.vue'));
}
</script>

<template>
  <div v-if="programmer" class="programmer-mode" aria-label="Режим программиста">
    <strong>{{ testing ? 'Режим тестера' : 'Режим гендиректора' }}</strong>
    <a v-if="workspaceUrl" class="btn slim" :href="workspaceUrl">
      {{ testing ? 'Режим гендиректора' : 'Режим тестера' }}
    </a>
    <button v-else-if="!testing" type="button" class="btn slim" disabled
      title="Адрес тестовой CRM ещё не настроен">Режим тестера</button>
    <button v-if="testing" type="button" class="btn slim" @click="openTools">Инструменты тестера</button>
  </div>
</template>

<style scoped>
.programmer-mode { display: flex; align-items: center; flex-wrap: wrap; gap: 6px; font-size: 12px; }
</style>
