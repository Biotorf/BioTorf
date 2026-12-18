<script setup>
// «Уведомления» (руководство v0.9 §7): просроченные задачи, контакты без
// действия, контроль пилотов, неоплаченные счета. Клик — переход к объекту.
import { useNotifications } from '@/composables/useNotifications';
import BackendBadge from '@/components/ui/BackendBadge.vue';
import ManualLink from '@/components/ui/ManualLink.vue';

const items = useNotifications();

function open(it) { it.open(); }
</script>

<template>
  <div>
    <div class="pagehead">
      <div>
        <h1>Уведомления</h1>
        <ManualLink />
        <div class="subtitle">События, требующие внимания: {{ items.length }}</div>
      <BackendBadge />
      </div>
    </div>

    <section class="panel">
      <div v-if="!items.length" class="empty">Все задачи в графике — уведомлений нет 👍</div>
      <div v-for="(it, i) in items" :key="i" class="insight actionable" @click="open(it)">
        <span class="dot" :style="{ background: it.sev === 'red' ? '#c62828' : '#e08a00' }"></span>
        <div><b>{{ it.title }}</b><div class="mini">{{ it.meta }}</div></div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.dot { width: 10px; height: 10px; border-radius: 50%; flex-shrink: 0; margin-top: 4px; }
</style>
