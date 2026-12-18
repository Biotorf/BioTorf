<script setup>
import { nextTick, onMounted, ref } from 'vue';
import { useUiStore } from '@/stores/ui';

const props = defineProps({ section: { type: String, default: 'start' } });
const ui = useUiStore();
const article = ref(null);
const content = ref('');
const error = ref('');

function jump(section) {
  const target = [...article.value.querySelectorAll('[id]')].find((item) => item.id === section);
  target?.scrollIntoView({ block: 'start' });
}

function followLink(event) {
  const href = event.target.closest('a')?.getAttribute('href');
  if (href?.startsWith('/#/')) {
    event.preventDefault();
    ui.closeModal();
    location.hash = href.slice(1);
  } else if (href?.startsWith('#')) {
    event.preventDefault();
    jump(href.slice(1));
  }
}

onMounted(async () => {
  try {
    const response = await fetch('/manual.html');
    if (!response.ok) throw new Error();
    const document = new DOMParser().parseFromString(await response.text(), 'text/html');
    const main = document.querySelector('main');
    if (!main) throw new Error();
    content.value = main.innerHTML;
    await nextTick();
    if (props.section !== 'start') jump(props.section);
  } catch {
    error.value = 'Не удалось загрузить справку. Откройте её ещё раз после восстановления связи.';
  }
});
</script>

<template>
  <article ref="article" class="manual-panel" @click="followLink">
    <div v-if="content" v-html="content"></div>
    <p v-else role="status">{{ error || 'Загрузка справки…' }}</p>
  </article>
</template>

<style scoped>
.manual-panel { line-height: 1.55; }
.manual-panel :deep(section) { border-top: 1px solid var(--border); padding-block: 16px; }
.manual-panel :deep([id]) { scroll-margin-block: 12px; }
.manual-panel :deep(h1) { font-size: 23px; }
.manual-panel :deep(h3) { margin-top: 16px; margin-bottom: 5px; }
.manual-panel :deep(p) { margin-block: 7px; }
.manual-panel :deep(nav) { display: flex; flex-wrap: wrap; gap: 7px; padding-block: 12px; }
.manual-panel :deep(nav a),
.manual-panel :deep(.section-link) { display: inline-block; padding: 5px 9px; border-radius: 7px; color: var(--accent-ink); background: var(--accent-soft); }
.manual-panel :deep(.callout) { border-inline-start: 3px solid var(--primary); background: var(--surface-soft); padding: 8px 12px; }
</style>
