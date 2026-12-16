<script setup>
import ProgrammerMode from '@/components/layout/ProgrammerMode.vue';
import ServerStatusDot from '@/components/ui/ServerStatusDot.vue';
import SessionCountdown from '@/components/auth/SessionCountdown.vue';
import { computed } from 'vue';
import { useUiStore } from '@/stores/ui';
import MiniProfile from '@/components/auth/MiniProfile.vue';
import ThemeToggle from '@/components/ui/ThemeToggle.vue';

defineProps({
  serverResponding: Boolean,
  sessionSeconds: { type: Number, default: null },
  sessionEndsAt: { type: Number, default: null },
});
const emit = defineEmits(['start-training']);
const ui = useUiStore();
const navigation = [
  { name: 'Продажи', views: [['journey', 'Маршруты'], ['pipeline', 'Воронка'], ['orders', 'Заказы'], ['finance', 'Финансы']] },
  { name: 'Операции', views: [['shipments', 'Поставки и отгрузки'], ['production', 'Производство'], ['warehouse', 'Склад'], ['products', 'Каталог']] },
  { name: 'Задачи', views: [['tasks', 'Задачи'], ['calendar', 'Календарь'], ['automation', 'Автоматизация']] },
];
const section = computed(() => navigation.find((group) => group.views.some(([key]) => key === ui.view)));
const searchable = computed(() => ['orders', 'pilots'].includes(ui.view));
</script>

<template>
  <header class="topbar">
    <nav v-if="section" class="section-nav" :aria-label="section.name">
      <a v-for="[key, label] in section.views" :key="key" :href="'#/' + key"
         :aria-current="ui.view === key ? 'page' : undefined">{{ label }}<ServerStatusDot :online="serverResponding" /></a>
    </nav>
    <label v-if="searchable" class="search">
      <span aria-hidden="true">⌕</span>
      <input v-model="ui.search" type="search" aria-label="Поиск по разделу" placeholder="Поиск по разделу" />
    </label>
    <ProgrammerMode />
    <div class="topright profile">
      <SessionCountdown :seconds="sessionSeconds" :ends-at="sessionEndsAt" />
      <button type="button" class="btn slim training-trigger" @click="emit('start-training', $event)">Обучение</button>
      <ThemeToggle />
      <MiniProfile />
    </div>
  </header>
</template>

<style scoped>
.topbar { min-height: 56px; height: auto; padding-block: 7px; gap: 10px; }
.profile { margin-inline-start: auto; min-width: 0; }
.section-nav { min-width: 0; display: flex; align-items: center; gap: 4px; overflow-x: auto; }
.section-nav a { flex: none; font-size: 13px; color: var(--muted); text-decoration: none; padding: 7px 9px; border-radius: 7px; white-space: nowrap; }
.section-nav a:hover, .section-nav [aria-current="page"] { background: var(--accent-soft); color: var(--accent-ink); }
.section-nav [aria-current="page"] { font-weight: 720; }
@media(max-width: 750px) {
  .section-nav { flex: 1 0 100%; order: 2; }
  .search { order: 3; }
}
@media (max-width: 390px) {
  .profile { gap: 6px; }
  .profile :deep(.avatar-btn) { padding-inline: 5px; }
  .profile :deep(.who) { display: none; }
}
</style>
