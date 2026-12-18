<script setup>
import { Moon, Sun } from 'lucide-vue-next';
import { onBeforeUnmount, onMounted, reactive } from 'vue';

defineProps({ full: Boolean });
const settings = reactive({
  mode: 'system', accent: 'green', corners: 'rounded', density: 'standard',
  text: 'standard', stripes: 'standard', motion: 'system',
});
const defaults = { ...settings };
const accents = [
  ['green', 'Зелёный', '#25865f'], ['violet', 'Фиолетовый', '#7950bb'],
  ['blue', 'Синий', '#3169b4'], ['amber', 'Янтарный', '#9c6400'], ['rose', 'Розовый', '#b34771'],
];
const fields = [
  { key: 'corners', label: 'Углы', options: [['rounded', 'Скруглённые'], ['soft', 'Слегка скруглённые'], ['square', 'Прямые']] },
  { key: 'density', label: 'Плотность', options: [['standard', 'Обычная'], ['compact', 'Компактная'], ['spacious', 'Свободная']] },
  { key: 'text', label: 'Размер текста', options: [['standard', 'Обычный'], ['large', 'Крупный']] },
  { key: 'stripes', label: 'Строки таблиц', options: [['standard', 'Обычные'], ['striped', 'Чередующийся фон']] },
  { key: 'motion', label: 'Анимация', options: [['system', 'Как в системе'], ['reduced', 'Минимальная']] },
];
const view = reactive({ dark: false });
function sync() {
  const dataset = document.documentElement.dataset;
  for (const key of Object.keys(defaults)) settings[key] = dataset[key] || defaults[key];
  view.dark = dataset.theme === 'dark';
}
function apply(patch) {
  window.dispatchEvent(new CustomEvent('biotorf:set-appearance', { detail: patch }));
}
sync();
onMounted(() => window.addEventListener('biotorf:appearance-changed', sync));
onBeforeUnmount(() => window.removeEventListener('biotorf:appearance-changed', sync));
</script>

<template>
  <div v-if="full" class="appearance-editor">
    <fieldset class="appearance-group">
      <legend>Тема</legend>
      <div class="theme-modes" data-tour="theme-switch">
        <button v-for="[key, label] in [['light', 'Светлая'], ['dark', 'Тёмная'], ['system', 'Системная']]"
          :key="key" class="btn slim" type="button" :aria-pressed="settings.mode === key" @click="apply({ mode: key })">{{ label }}</button>
      </div>
    </fieldset>
    <fieldset class="appearance-group">
      <legend>Цвет акцента</legend>
      <div class="swatches">
        <button v-for="[key, label, color] in accents" :key="key" type="button" class="swatch"
          :title="label" :aria-label="label" :aria-pressed="settings.accent === key"
          :style="{ '--swatch': color }" @click="apply({ accent: key })">
          <span aria-hidden="true">{{ settings.accent === key ? '✓' : '' }}</span>
        </button>
      </div>
    </fieldset>

    <div class="appearance-options">
      <label v-for="field in fields" :key="field.key" class="field">
        <span>{{ field.label }}</span>
        <select class="select" :value="settings[field.key]" @change="apply({ [field.key]: $event.target.value })">
          <option v-for="[key, label] in field.options" :key="key" :value="key">{{ label }}</option>
        </select>
      </label>
    </div>

    <div class="panel appearance-preview">
      <div class="preview-head"><strong>Предпросмотр</strong><span class="btn primary slim">Открыть</span></div>
      <table class="table" aria-label="Пример таблицы">
        <thead><tr><th>Товар</th><th>Количество</th></tr></thead>
        <tbody><tr><td>BioTorf Agro</td><td>10 шт.</td></tr><tr><td>BioTorf Home</td><td>24 шт.</td></tr></tbody>
      </table>
    </div>
    <button class="btn slim ghost" type="button" @click="apply(defaults)">Сбросить внешний вид</button>
  </div>
  <button v-else type="button" class="btn slim theme-toggle" role="switch" aria-label="Тёмная тема"
    :aria-checked="view.dark" @click="apply({ mode: view.dark ? 'light' : 'dark' })">
    <Moon v-if="view.dark" :size="18" aria-hidden="true" />
    <Sun v-else :size="18" aria-hidden="true" />
    Тёмная тема
  </button>
</template>

<style scoped>
.appearance-editor { display: grid; gap: 12px; }
.appearance-editor > button { justify-self: start; }
.appearance-group { margin: 0; padding: 0; min-width: 0; border: 0; }
.appearance-group legend { margin-bottom: 5px; font-weight: 650; }
.theme-modes, .swatches, .preview-head, .theme-toggle { display: flex; align-items: center; gap: 7px; }
.theme-modes { flex-wrap: wrap; }
.theme-modes button[aria-pressed="true"] { background: var(--accent-soft); border-color: var(--accent-border); color: var(--accent-ink); }
.swatch { display: grid; place-items: center; width: 42px; height: 42px; border: 1px solid var(--border); background: var(--panel); border-radius: 50%; }
.swatch span { display: grid; place-items: center; width: 26px; height: 26px; background: var(--swatch); border-radius: 50%; color: white; font-weight: 750; }
.swatch[aria-pressed="true"] { border-color: var(--accent-ink); box-shadow: inset 0 0 0 1px var(--accent-ink); }
.appearance-options { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); }
.appearance-preview { padding: 10px 12px; overflow-x: auto; }
.preview-head { justify-content: space-between; margin-bottom: 5px; }
.preview-head .btn { cursor: default; }
</style>
