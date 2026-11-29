<script setup>
import { ref, watch } from 'vue';
import { useDbStore } from '@/stores/db';
import { conductShipment } from '@/api/inventoryClient';

const props = defineProps({ collection: { type: String, required: true }, documentId: { type: String, required: true }, alreadyPosted: Boolean });
const db = useDbStore();
const busy = ref(false);
const posted = ref(false);
const error = ref('');
watch(() => props.documentId, () => { posted.value = false; error.value = ''; });

async function conduct() {
  if (busy.value) return;
  busy.value = true;
  error.value = '';
  try {
    await db.pushCrmState();
    await conductShipment(props.collection, props.documentId);
    posted.value = true;
    db.pullCrmState().catch(() => {});
  } catch (cause) {
    error.value = cause.message;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <button type="button" class="btn slim ghost" :disabled="busy || posted || alreadyPosted" @click="conduct">
    {{ busy ? 'Проведение…' : (posted || alreadyPosted) ? 'Отгрузка проведена' : 'Провести отгрузку' }}
  </button>
  <span v-if="error" class="mini danger-text" role="alert">{{ error }}</span>
</template>
