<script setup>
import { CircleHelp } from 'lucide-vue-next';
import { computed } from 'vue';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();

// раздел приложения → якорь главы в manual.html
const VIEW_TO_SECTION = {
  dashboard:   'start',
  crm:         'crm',
  comms:       'comms',
  pipeline:    'pipeline',
  journey:     'pipeline',
  pilots:      'pilots',
  orders:      'rules',
  shipments:   'logistics',
  tasks:       'tasks',
  calendar:    'regiment',
  products:    'products',
  production:  'warehouse',
  warehouse:   'warehouse',
  finance:     'quotes',
  analytics:   'analytics',
  knowledge:   'start',
  social:      'marketing',
  media:       'marketing',
  notifications: 'regiment',
  employees:   'roles',
};

const section = computed(() => VIEW_TO_SECTION[ui.view] || 'start');
</script>

<template>
  <button type="button" class="btn slim manual-link" aria-label="Справка по разделу"
    title="Справка по разделу" @click="ui.openManual(section)"><CircleHelp :size="17" aria-hidden="true" /></button>
</template>

<style scoped>
.manual-link { display: inline-grid; place-items: center; padding: 5px; width: 30px; height: 30px; border-radius: 50%; }
</style>
