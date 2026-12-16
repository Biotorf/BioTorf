<script setup>
import { computed } from 'vue';

const props = defineProps({
  seconds: { type: Number, default: null },
  endsAt: { type: Number, default: null },
});
const time = computed(() => {
  const remaining = props.seconds ?? 0;
  const days = Math.floor(remaining / 86400);
  const hours = Math.floor(remaining / 3600) % 24;
  const minutes = Math.floor(remaining / 60) % 60;
  const seconds = remaining % 60;
  const clock = [hours, minutes, seconds].map((part) => String(part).padStart(2, '0')).join(':');
  return days ? days + ' д. ' + clock : clock;
});
const endLabel = computed(() => props.endsAt
  ? 'Сессия истекает ' + new Intl.DateTimeFormat('ru-RU', { dateStyle: 'medium', timeStyle: 'short' }).format(props.endsAt)
  : '');
</script>

<template>
  <span v-if="seconds !== null" class="session-countdown" :class="{ soon: seconds < 300 }"
    role="timer" aria-label="До окончания сессии" :title="endLabel">
    <span class="countdown-label">Сессия</span> {{ time }}
  </span>
</template>

<style scoped>
.session-countdown { font-size: 12px; color: var(--muted); white-space: nowrap; font-variant-numeric: tabular-nums; }
.session-countdown.soon { color: var(--danger, #b65431); font-weight: 700; }
@media (max-width: 520px) { .countdown-label { display: none; } }
</style>
