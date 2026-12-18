<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Send } from 'lucide-vue-next';
import { employeeMessagesApi } from '@/api/crmClient';
import { useUiStore } from '@/stores/ui';

const props = defineProps({ initialPeer: { type: String, default: '' } });
const ui = useUiStore();
const people = ref([]);
const search = ref('');
const colleagues = computed(() => {
  const query = search.value.trim().toLocaleLowerCase('ru');
  return people.value.filter((item) => [item.name, item.login, item.position].some(
    (value) => String(value || '').toLocaleLowerCase('ru').includes(query),
  ));
});
const peer = ref(props.initialPeer);
const history = ref([]);
const earlier = ref([]);
const moreHistory = ref(true);
const loadingEarlier = ref(false);
const transcript = ref(null);
const text = ref('');
const busy = ref(false);
const error = ref('');
const loading = ref(false);
const person = computed(() => people.value.find((item) => item.login === peer.value));
const date = new Intl.DateTimeFormat('ru-RU', { dateStyle: 'short', timeStyle: 'short' });
let timer;
let requestVersion = 0;

async function refresh() {
  const who = peer.value;
  if (!who || document.hidden) return;
  const version = ++requestVersion;
  try {
    const rows = await employeeMessagesApi.thread(who);
    if (version !== requestVersion) return;
    const changed = history.value.at(-1)?.id !== rows.at(-1)?.id;
    history.value = rows;
    if (changed) {
      await nextTick();
      if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight;
    }
    const ids = rows.filter((row) => row.recipient === ui.login && !row.readAt).map((row) => row.id);
    if (ids.length && version === requestVersion) {
      await employeeMessagesApi.read(who, ids);
      window.dispatchEvent(new Event('biotorf-employee-messages'));
    }
  } catch (failure) {
    if (version === requestVersion) error.value = failure.message;
  } finally {
    if (version === requestVersion) loading.value = false;
  }
}

watch(peer, () => {
  requestVersion += 1;
  history.value = [];
  earlier.value = [];
  moreHistory.value = true;
  text.value = '';
  error.value = '';
  loading.value = Boolean(peer.value);
  refresh();
}, { immediate: true });

onMounted(async () => {
  timer = setInterval(refresh, 8000);
  try {
    people.value = await employeeMessagesApi.people();
  } catch (failure) {
    error.value = failure.message;
  }
});
onBeforeUnmount(() => {
  requestVersion += 1;
  clearInterval(timer);
});

async function loadEarlier() {
  const who = peer.value;
  const first = earlier.value[0] || history.value[0];
  if (!first || loadingEarlier.value) return;
  loadingEarlier.value = true;
  try {
    const rows = await employeeMessagesApi.thread(who, first);
    if (peer.value !== who) return;
    earlier.value = [...rows, ...earlier.value];
    moreHistory.value = rows.length === 100;
    const unread = rows.filter((row) => row.recipient === ui.login && !row.readAt).map((row) => row.id);
    if (unread.length) {
      await employeeMessagesApi.read(who, unread);
      window.dispatchEvent(new Event('biotorf-employee-messages'));
    }
  } catch (failure) {
    if (peer.value === who) error.value = failure.message;
  } finally { loadingEarlier.value = false; }
}

async function send() {
  const value = text.value.trim();
  if (!value || !person.value || busy.value) return;
  busy.value = true;
  error.value = '';
  try {
    await employeeMessagesApi.send(peer.value, value);
    text.value = '';
    await refresh();
  } catch (failure) {
    error.value = failure.message;
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="employee-chat">
    <aside class="colleague-list" aria-label="Коллеги">
      <input v-model="search" class="input" type="search" aria-label="Поиск коллег" placeholder="Найти коллегу">
      <p v-if="!colleagues.length" class="mini">Коллеги не найдены.</p>
      <button v-for="item in colleagues" :key="item.login" type="button" class="colleague"
        :aria-pressed="peer === item.login" :disabled="busy" @click="peer = item.login">
        <strong>{{ item.name }}</strong>
        <span v-if="item.position" class="mini">{{ item.position }}</span>
      </button>
    </aside>
    <div class="conversation">
    <h2 v-if="peer">{{ person?.name || peer }}</h2>
    <p v-else class="mini">Выберите коллегу, чтобы открыть переписку.</p>
    <div v-if="peer" ref="transcript" class="transcript" aria-label="История переписки">
      <p v-if="loading" class="mini">Загрузка переписки…</p>
      <p v-else-if="!history.length" class="mini">Сообщений пока нет.</p>
      <button v-if="history.length === 100 && moreHistory" type="button" class="btn slim ghost"
        :disabled="loadingEarlier" @click="loadEarlier">Загрузить предыдущие</button>
      <article v-for="message in [...earlier, ...history]" :key="message.id" class="bubble" :class="{ own: message.sender === ui.login }">
        <div>{{ message.body }}</div>
        <small>{{ date.format(new Date(message.createdAt)) }}</small>
      </article>
    </div>
    <form v-if="person" class="composer" @submit.prevent="send">
      <textarea v-model="text" class="input" rows="2" maxlength="4000" aria-label="Текст сообщения" placeholder="Написать сообщение…" :disabled="busy"></textarea>
      <button class="btn primary" type="submit" :disabled="busy || !text.trim()"><Send :size="16" aria-hidden="true" /> Отправить</button>
    </form>
    <p v-if="error" class="danger-text" role="alert">{{ error }}</p>
    </div>
  </div>
</template>

<style scoped>
.employee-chat { display: grid; grid-template-columns: minmax(160px, 230px) minmax(0, 1fr); gap: 16px; }
.colleague-list, .conversation { min-width: 0; display: grid; gap: 8px; align-content: start; }
.colleague-list { max-height: 60vh; overflow: auto; }
.colleague { display: grid; gap: 2px; text-align: start; border: 0; border-radius: 9px; padding: 8px; color: var(--ink); background: var(--surface-soft); }
.colleague[aria-pressed="true"] { background: var(--accent-soft); color: var(--accent-ink); }
@media (max-width: 620px) {
  .employee-chat { grid-template-columns: 1fr; }
  .colleague-list { max-height: 190px; }
}
.transcript { display: flex; flex-direction: column; gap: 8px; overflow: auto; min-height: 155px; max-height: 47vh; padding: 12px; border-radius: 12px; background: var(--surface-soft); }
.bubble { align-self: flex-start; background: var(--panel); border: 1px solid var(--border); border-radius: 12px 12px 12px 3px; padding: 7px 10px; max-width: 88%; white-space: pre-wrap; overflow-wrap: anywhere; }
.bubble.own { align-self: flex-end; background: var(--accent-soft); border-color: var(--accent-border); border-radius: 12px 12px 3px 12px; }
.bubble small { display: block; margin-top: 4px; color: var(--muted); font-size: 10px; }
.composer { display: grid; gap: 8px; }
.composer button { justify-self: end; display: inline-flex; gap: 7px; align-items: center; }
</style>
