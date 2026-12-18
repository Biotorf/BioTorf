<script setup>
import ServerStatusDot from '@/components/ui/ServerStatusDot.vue';
import { computed } from 'vue';
import { navigationGroup, navigationGroups } from '@/data/navigation';
import { useUiStore } from '@/stores/ui';

defineProps({ serverResponding: Boolean });
const ui = useUiStore();

const activeSection = computed(() => navigationGroup(ui.view) || ui.view);
const primary = [
  ['dashboard', '⌂', 'Главная'],
  ['comms', '✉', 'Входящие'],
  ['crm', '♙', 'Клиенты'],
  ['journey', '↗', navigationGroups.journey.label],
  ['tasks', '☑', navigationGroups.tasks.label],
  ['warehouse', '▣', navigationGroups.warehouse.label],
];
const extra = [
  ['pilots', 'Агрономия'], ['registry', 'Все таблицы'], ['analytics', 'Аналитика'],
  ['social', 'Маркетинг'], ['media', 'Медиатека'], ['knowledge', 'База знаний'],
  ['notifications', 'Уведомления'],
];
</script>

<template>
  <aside class="sidebar">
    <a class="brand" href="#/dashboard" aria-label="BioTorf — главная">
      <span class="brand-mark" aria-hidden="true">🌱</span>
      <span><strong>BioTorf</strong><small>Рабочее пространство</small></span>
    </a>
    <nav class="nav main-nav" aria-label="Основные разделы">
      <button
        v-for="[key, icon, label] in primary" :key="key" :data-tour="'nav-' + key" type="button"
        :class="{ active: activeSection === key }" :aria-current="activeSection === key ? (ui.view === key ? 'page' : 'location') : undefined"
        @click="ui.go(key)"
      >
        <b aria-hidden="true">{{ icon }}</b>{{ label }}<ServerStatusDot :online="serverResponding" />
      </button>
    </nav>
    <nav class="nav extra-nav" aria-label="Инструменты и настройки">
      <div class="nav-label">Инструменты</div>
      <button v-for="[key, label] in extra" :key="key" :data-tour="'nav-' + key" type="button" :class="{ active: ui.view === key }" @click="ui.go(key)">{{ label }}<ServerStatusDot :online="serverResponding" /></button>
      <button v-if="ui.role === 'director'" type="button" :class="{ active: ui.view === 'employees' }" data-tour="nav-employees" @click="ui.go('employees')">Сотрудники и роли<ServerStatusDot :online="serverResponding" /></button>
      <button v-if="['director', 'operations'].includes(ui.role)" type="button" :class="{ active: ui.view === 'channels' }" data-tour="nav-channels" @click="ui.go('channels')">Каналы связи<ServerStatusDot :online="serverResponding" /></button>
      <button v-if="['director', 'operations'].includes(ui.role)" type="button" :class="{ active: ui.view === 'organization' }" data-tour="nav-organization" @click="ui.go('organization')">Настройки организации<ServerStatusDot :online="serverResponding" /></button>
      <a class="manual-entry" href="/manual.html#start" target="_blank" rel="noopener">Справка</a>
    </nav>
  </aside>
</template>

<style scoped>
.brand { text-decoration: none; color: inherit; }
.brand small { letter-spacing: normal; font-size: 11px; }
.main-nav { margin-top: 14px; }
.nav button { white-space: nowrap; }
.extra-nav { margin-top: 5px; padding-top: 6px; border-top: 1px solid var(--border); }
.extra-nav button, .manual-entry { font-size: 13px; padding: 7px 13px; }
.extra-nav .nav-label { padding-block-start: 7px; }
.manual-entry { display: block; text-decoration: none; color: inherit; }
@media(max-width: 750px) {
  .main-nav, .extra-nav { margin-top: 5px; }
  .extra-nav button, .manual-entry { padding-inline: 8px; white-space: nowrap; }
}
</style>
