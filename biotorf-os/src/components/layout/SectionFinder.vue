<script setup>
import { ArrowUpRight, Search, X } from 'lucide-vue-next';
import { computed, onMounted, onUnmounted, ref } from 'vue';
import { navigationGroups } from '@/data/navigation';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const dialog = ref(null);
const query = ref('');
const selected = ref(0);
const standalone = [
  ['dashboard', 'Главная'], ['comms', 'Входящие', 'коммуникации почта чат'],
  ['crm', 'Клиенты', 'компании поставщики'], ['products', 'Каталог товаров'], ['pilots', 'Агрономия'],
  ['registry', 'Все таблицы'], ['analytics', 'Аналитика'], ['social', 'Маркетинг'],
  ['media', 'Медиатека'], ['knowledge', 'База знаний'],
];
const routes = computed(() => [
  ...standalone.map(([key, name, aliases]) => ({ key, name, aliases })),
  ...Object.values(navigationGroups).flatMap(({ label, views }) =>
    views.map(([key, name]) => ({ key, name, group: label === name ? '' : label }))),
  ...(['director', 'programmer', 'operations'].includes(ui.role) ? [
    { key: 'organization', name: 'Настройки организации', aliases: 'реквизиты' },
    { key: 'channels', name: 'Каналы связи' },
  ] : []),
  ...(['director', 'programmer'].includes(ui.role) ? [{ key: 'employees', name: 'Сотрудники и роли' }] : []),
]);
const matches = computed(() => {
  const tokens = query.value.toLocaleLowerCase('ru').trim().split(/\s+/).filter(Boolean);
  return routes.value.filter(({ name, group, aliases }) => {
    const haystack = [name, group, aliases].filter(Boolean).join(' ').toLocaleLowerCase('ru');
    return tokens.every((token) => haystack.includes(token));
  });
});
function show() {
  if (dialog.value?.open) return;
  query.value = '';
  selected.value = 0;
  dialog.value?.showModal();
}
function shortcut(event) {
  if (event.defaultPrevented || !(event.ctrlKey || event.metaKey) || event.altKey || event.key.toLowerCase() !== 'k') return;
  if (dialog.value?.closest('[inert]')) return;
  event.preventDefault();
  show();
}
function navigate(route) {
  if (!route) return;
  dialog.value.close();
  ui.go(route.key);
}
function move(offset) {
  if (!matches.value.length) return;
  selected.value = (selected.value + offset + matches.value.length) % matches.value.length;
  dialog.value.querySelectorAll('.finder-result')[selected.value]?.scrollIntoView({ block: 'nearest' });
}
onMounted(() => window.addEventListener('keydown', shortcut));
onUnmounted(() => window.removeEventListener('keydown', shortcut));
</script>

<template>
  <button type="button" class="btn slim finder-trigger" aria-label="Найти раздел" title="Найти раздел (Ctrl/⌘ K)"
    aria-keyshortcuts="Control+k Meta+k" @click="show">
    <Search :size="17" aria-hidden="true" /><span>Найти раздел</span>
  </button>
  <dialog ref="dialog" class="panel finder" aria-label="Быстрый переход">
    <div class="finder-head">
      <Search :size="20" aria-hidden="true" />
      <input v-model="query" class="input" type="search" autofocus placeholder="Название раздела" aria-label="Название раздела"
        @input="selected = 0" @keydown.down.prevent="move(1)" @keydown.up.prevent="move(-1)"
        @keydown.enter.prevent="navigate(matches[selected])" />
      <button type="button" class="btn slim" aria-label="Закрыть поиск" @click="dialog.close()"><X :size="17" /></button>
    </div>
    <div class="finder-results">
      <p v-if="!matches.length" class="mini finder-empty" role="status">Разделы не найдены.</p>
      <button v-for="(route, index) in matches" :key="route.key" type="button" class="finder-result"
        :data-selected="index === selected" @click="navigate(route)">
        <span>{{ route.name }}<small v-if="route.group">{{ route.group }}</small></span>
        <ArrowUpRight :size="15" aria-hidden="true" />
      </button>
    </div>
  </dialog>
</template>

<style scoped>
.finder-trigger { display: inline-flex; gap: 7px; align-items: center; justify-content: center; white-space: nowrap; }
.finder { width: min(460px, calc(100vw - 24px)); max-height: min(520px, 85dvh); padding: 12px; color: var(--ink); background: var(--panel); overflow: hidden; }
.finder[open] { display: grid; grid-template-rows: auto minmax(0, 1fr); gap: 8px; }
.finder::backdrop { background: #10191480; }
.finder-head { display: flex; align-items: center; gap: 8px; color: var(--muted); }
.finder-head > svg { flex: none; }
.finder-head button { display: grid; place-items: center; }
.finder-results { overflow: auto; padding: 3px; }
.finder-result { display: flex; justify-content: space-between; align-items: center; gap: 8px; text-align: start; width: 100%; min-height: 44px; padding: 6px 9px; color: var(--ink); background: transparent; border: 0; border-radius: 8px; }
.finder-result:is(:hover, [data-selected="true"]) { background: var(--accent-soft); color: var(--accent-ink); }
.finder-result small { display: block; color: var(--muted); }
.finder-empty { padding: 12px 9px; margin: 0; }
@media (max-width: 1150px) { .finder-trigger span { display: none; } }
</style>
