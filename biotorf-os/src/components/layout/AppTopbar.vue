<script setup>
import ProgrammerMode from '@/components/layout/ProgrammerMode.vue';
import ServerStatusDot from '@/components/ui/ServerStatusDot.vue';
import SessionCountdown from '@/components/auth/SessionCountdown.vue';
import { computed, nextTick, ref, watch } from 'vue';
import { navigationGroup, navigationGroups } from '@/data/navigation';
import { useUiStore } from '@/stores/ui';
import MiniProfile from '@/components/auth/MiniProfile.vue';
import SectionFinder from '@/components/layout/SectionFinder.vue';
import WorkspaceTools from '@/components/layout/WorkspaceTools.vue';

defineProps({
  serverResponding: Boolean,
  sessionSeconds: { type: Number, default: null },
  sessionEndsAt: { type: Number, default: null },
});
const emit = defineEmits(['start-training']);
const ui = useUiStore();
const sectionKey = computed(() => navigationGroup(ui.view));
const section = computed(() => navigationGroups[sectionKey.value]);
const tabs = ref(null);
watch(() => ui.view, async () => {
  await nextTick();
  const nav = tabs.value;
  const active = nav?.querySelector('[aria-current="page"]');
  if (active && nav.scrollWidth > nav.clientWidth) {
    const { left, right } = active.getBoundingClientRect();
    const bounds = nav.getBoundingClientRect();
    if (left < bounds.left) nav.scrollLeft += left - bounds.left;
    if (right > bounds.right) nav.scrollLeft += right - bounds.right;
  }
}, { immediate: true });
const searchable = computed(() => ['orders', 'pilots'].includes(ui.view));
</script>

<template>
  <header class="topbar">
    <nav v-if="section" ref="tabs" class="section-nav" :aria-label="section.label">
      <a v-for="[key, label] in section.views" :key="key" :href="'#/' + key"
         :data-tour="key !== sectionKey ? 'nav-' + key : undefined" :aria-current="ui.view === key ? 'page' : undefined">{{ label }}<ServerStatusDot :online="serverResponding" /></a>
    </nav>
    <label v-if="searchable" class="search">
      <span aria-hidden="true">⌕</span>
      <input v-model="ui.search" type="search" aria-label="Поиск по разделу" placeholder="Поиск по разделу" />
    </label>
    <ProgrammerMode />
    <div class="topright profile">
      <SessionCountdown :seconds="sessionSeconds" :ends-at="sessionEndsAt" />
      <button type="button" class="btn slim training-trigger" @click="emit('start-training', $event)">Обучение</button>
      <SectionFinder />
      <WorkspaceTools />
      <MiniProfile />
    </div>
  </header>
</template>

<style scoped>
.topbar { min-height: 56px; height: auto; padding-block: 7px; gap: 10px; }
.profile { margin-inline-start: auto; min-width: 0; flex-wrap: wrap; justify-content: flex-end; }
.section-nav { min-width: 0; display: flex; align-items: center; gap: 4px; overflow-x: auto; }
.section-nav a { flex: none; font-size: 13px; color: var(--muted); text-decoration: none; padding: 7px 9px; border-radius: 7px; white-space: nowrap; }
.section-nav a:hover, .section-nav [aria-current="page"] { background: var(--accent-soft); color: var(--accent-ink); }
.section-nav [aria-current="page"] { font-weight: 720; }
@media(max-width: 750px) {
  .section-nav { flex: 1 0 100%; order: 2; }
  .section-nav a { display: inline-flex; align-items: center; gap: 3px; }
  .search { order: 3; }
}
@media (max-width: 390px) {
  .profile { gap: 6px; }
  .profile :deep(.avatar-btn) { padding-inline: 5px; }
  .profile :deep(.who) { display: none; }
}
</style>
