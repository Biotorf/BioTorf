<script setup>
import {
  BookOpen, Boxes, ChartNoAxesColumn, CircleHelp, ClipboardCheck,
  Flower2, Package, House, Image, Inbox, Megaphone, Table2, TrendingUp, Users,
} from 'lucide-vue-next';
import ServerStatusDot from '@/components/ui/ServerStatusDot.vue';
import { computed } from 'vue';
import { navigationGroup, navigationGroups } from '@/data/navigation';
import { useUiStore } from '@/stores/ui';

defineProps({ serverResponding: Boolean });
const ui = useUiStore();

const activeSection = computed(() => navigationGroup(ui.view) || ui.view);
const primary = [
  ['dashboard', House, 'Главная'],
  ['comms', Inbox, 'Входящие'],
  ['crm', Users, 'Клиенты'],
  ['journey', TrendingUp, navigationGroups.journey.label],
  ['tasks', ClipboardCheck, navigationGroups.tasks.label],
  ['warehouse', Boxes, navigationGroups.warehouse.label],
  ['products', Package, 'Каталог товаров'],
];
const extra = [
  ['pilots', Flower2, 'Агрономия'], ['registry', Table2, 'Все таблицы'], ['analytics', ChartNoAxesColumn, 'Аналитика'],
  ['social', Megaphone, 'Маркетинг'], ['media', Image, 'Медиатека'], ['knowledge', BookOpen, 'База знаний'],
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
        <component :is="icon" class="menu-icon" aria-hidden="true" />{{ label }}<ServerStatusDot :online="serverResponding" />
      </button>
    </nav>
    <nav class="nav extra-nav" aria-label="Инструменты и настройки">
      <div class="nav-label">Инструменты</div>
      <button v-for="[key, icon, label] in extra" :key="key" :data-tour="'nav-' + key" type="button" :class="{ active: ui.view === key }" :aria-current="ui.view === key ? 'page' : undefined" @click="ui.go(key)"><component :is="icon" class="menu-icon" aria-hidden="true" />{{ label }}<ServerStatusDot :online="serverResponding" /></button>
      <button type="button" class="manual-entry" @click="ui.openManual()"><CircleHelp class="menu-icon" aria-hidden="true" />Справка</button>
    </nav>
  </aside>
</template>

<style scoped>
.menu-icon { width: 18px; height: 18px; flex: none; stroke-width: 1.8; }
.brand { text-decoration: none; color: inherit; }
.brand small { letter-spacing: normal; font-size: 11px; }
.main-nav { margin-top: 14px; }
.nav button { white-space: nowrap; }
.nav button.active .menu-icon { color: var(--green); stroke-width: 2.2; }
.extra-nav { margin-top: 5px; padding-top: 6px; border-top: 1px solid var(--border); }
.extra-nav button, .manual-entry { font-size: 13px; padding: 7px 13px; }
.extra-nav .nav-label { padding-block-start: 7px; }
.manual-entry { display: block; text-decoration: none; color: inherit; }
@media(max-width: 750px) {
  .main-nav, .extra-nav { margin-top: 5px; }
  .nav { scrollbar-width: thin; }
  .nav button { font-size: 13px; gap: 6px; }
  .menu-icon { width: 16px; height: 16px; }
  .extra-nav button, .manual-entry { padding-inline: 8px; white-space: nowrap; }
}
</style>
