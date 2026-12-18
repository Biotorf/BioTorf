<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { Image, Play } from 'lucide-vue-next';
import { employeeMessagesApi } from '@/api/crmClient';

const props = defineProps({ id: String, kind: String });
const anchor = ref(null);
const url = ref('');
const busy = ref(false);
const error = ref('');
let observer;
let mounted = true;

async function load() {
  if (busy.value || url.value) return;
  busy.value = true;
  error.value = '';
  try {
    const content = await employeeMessagesApi.attachment(props.id);
    if (mounted) url.value = URL.createObjectURL(content);
  } catch (failure) {
    if (mounted) error.value = failure.message;
  } finally { busy.value = false; }
}

onMounted(() => {
  if (props.kind !== 'photo' || !('IntersectionObserver' in window)) return;
  observer = new IntersectionObserver((entries) => {
    if (entries.some((entry) => entry.isIntersecting)) {
      observer.disconnect();
      load();
    }
  });
  observer.observe(anchor.value);
});
onBeforeUnmount(() => {
  mounted = false;
  observer?.disconnect();
  if (url.value) URL.revokeObjectURL(url.value);
});
</script>

<template>
  <div ref="anchor" class="message-attachment">
    <img v-if="url && kind === 'photo'" :src="url" alt="Фото из переписки">
    <video v-else-if="url && kind === 'video'" :src="url" controls playsinline preload="metadata" aria-label="Видео из переписки"></video>
    <audio v-else-if="url" :src="url" controls autoplay aria-label="Голосовое сообщение"></audio>
    <button v-else type="button" class="btn slim ghost" :disabled="busy" @click="load">
      <component :is="kind === 'photo' ? Image : Play" :size="16" aria-hidden="true" />
      {{ busy ? 'Загрузка…' : kind === 'photo' ? 'Показать фото' : kind === 'video' ? 'Показать видео' : 'Голосовое сообщение' }}
    </button>
    <p v-if="error" class="mini danger-text" role="alert">{{ error }}</p>
  </div>
</template>

<style scoped>
.message-attachment img { display: block; width: auto; max-width: min(100%, 360px); max-height: 340px; border-radius: 9px; object-fit: contain; }
.message-attachment video { display: block; width: min(100%, 360px); max-height: 340px; border-radius: 9px; }
.message-attachment audio { max-width: 100%; }
.message-attachment button { display: inline-flex; gap: 6px; align-items: center; }
</style>
