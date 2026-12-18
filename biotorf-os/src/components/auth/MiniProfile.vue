<script setup>
import { computed } from 'vue';
import { useUiStore } from '@/stores/ui';
import { authState } from '@/api/authClient';

const ui = useUiStore();
const fullName = computed(() => ui.name || authState.user?.name || ui.login || 'Сотрудник');
const initial = computed(() => (String(fullName.value).trim()[0] || '?').toUpperCase());
const roleLabel = computed(() => ({
  director: 'Генеральный директор', pending: 'Ожидает подтверждения',
  sales: 'Продажи', agronomist: 'Агроном', logistics: 'Логистика',
  production: 'Производство', finance: 'Финансы',
}[ui.role] || ui.role || ''));

</script>

<template>
  <button type="button" class="avatar-btn" :class="{ active: ui.view === 'profile' }"
    :title="`Личный профиль · ${fullName}`" :aria-label="`Личный профиль · ${fullName}`" @click="ui.openMyProfile()">
    <span class="avatar">{{ initial }}</span>
    <span class="who"><b>{{ fullName }}</b><i>{{ roleLabel }}</i></span>
  </button>
</template>

<style scoped>
.avatar-btn{display:flex;align-items:center;gap:8px;background:none;border:1px solid transparent;
  border-radius:10px;padding:4px 8px;cursor:pointer;font:inherit;color:inherit}
.avatar-btn:hover,.avatar-btn.active{background:var(--surface-hover);border-color:var(--border)}
.avatar{width:28px;height:28px;border-radius:50%;background:var(--accent-soft);color:var(--accent-ink);
  display:grid;place-items:center;font-size:13px;font-weight:700;flex:none}
.who{display:flex;flex-direction:column;align-items:flex-start;line-height:1.15;max-width:140px}
.who b{font-size:12.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:140px}
.who i{font-style:normal;font-size:10.5px;color:var(--muted)}
</style>
