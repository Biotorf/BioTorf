<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { Camera, CircleUserRound, Mic, Send, Square, X } from 'lucide-vue-next';
import EmployeeAttachment from './EmployeeAttachment.vue';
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
const profile = ref(null);
const showProfile = ref(false);
const profileFields = { position: 'Должность', department: 'Отдел', location: 'Офис / город',
  phone: 'Рабочий телефон', email: 'E-mail', telegram: 'Telegram', extension: 'Добавочный', workHours: 'Рабочие часы' };
const avatarLetter = (name) => String(name || '?').trim().slice(0, 1).toUpperCase();
const photoInput = ref(null);
const draftFile = ref(null);
const draftKind = ref('');
const previewUrl = ref('');
const recording = ref(false);
const requestingMic = ref(false);
let recorder;
let stream;
let recordingTimeout;
let mounted = true;

function clearAttachment() {
  draftFile.value = null;
  previewUrl.value = '';
  draftKind.value = '';
}

watch(previewUrl, (_, previous) => {
  if (previous) URL.revokeObjectURL(previous);
});

function setAttachment(file, kind) {
  if (!file || !file.size) return;
  if (file.size > 8 * 1024 * 1024) {
    error.value = 'Вложение должно весить до 8 МБ.';
    return;
  }
  draftFile.value = file;
  draftKind.value = kind;
  previewUrl.value = URL.createObjectURL(file);
}

function choosePhoto(event) {
  error.value = '';
  setAttachment(event.target.files[0], 'photo');
  event.target.value = '';
}

function stopRecording() {
  clearTimeout(recordingTimeout);
  if (recorder?.state === 'recording') recorder.stop();
  stream?.getTracks().forEach((track) => track.stop());
  stream = null;
  recording.value = false;
}

async function startRecording() {
  if (recording.value || requestingMic.value || busy.value) return;
  requestingMic.value = true;
  error.value = '';
  const who = peer.value;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    if (!mounted || peer.value !== who) {
      stopRecording();
      return;
    }
    const parts = [];
    const capture = new MediaRecorder(stream);
    recorder = capture;
    capture.addEventListener('dataavailable', (event) => {
      if (event.data.size) parts.push(event.data);
    });
    capture.addEventListener('stop', () => {
      if (mounted && peer.value === who) setAttachment(new Blob(parts, { type: capture.mimeType }), 'voice');
    });
    capture.start();
    recording.value = true;
    recordingTimeout = setTimeout(stopRecording, 120000);
  } catch {
    stopRecording();
    error.value = 'Не удалось включить микрофон. Проверьте разрешение на запись звука.';
  } finally {
    requestingMic.value = false;
  }
}

async function toggleProfile() {
  showProfile.value = !showProfile.value;
  if (!showProfile.value || profile.value) return;
  const who = peer.value;
  try {
    const data = await employeeMessagesApi.profile(who);
    if (peer.value === who) profile.value = data;
  } catch (failure) {
    if (peer.value === who) error.value = failure.message;
  }
}

async function sendAttachment() {
  if (!draftFile.value || !person.value || busy.value) return;
  busy.value = true;
  error.value = '';
  try {
    await employeeMessagesApi.attach(peer.value, draftFile.value, draftKind.value);
    clearAttachment();
    await refresh();
  } catch (failure) {
    error.value = failure.message;
  } finally { busy.value = false; }
}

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
  stopRecording();
  clearAttachment();
  showProfile.value = false;
  profile.value = null;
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
  mounted = false;
  stopRecording();
  if (previewUrl.value) URL.revokeObjectURL(previewUrl.value);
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
        :aria-pressed="peer === item.login" :disabled="busy || recording || requestingMic" @click="peer = item.login">
        <span class="chat-avatar" aria-hidden="true">{{ avatarLetter(item.name) }}</span>
        <span class="colleague-text"><strong>{{ item.name }}</strong>
        <small v-if="item.position">{{ item.position }}</small></span>
      </button>
    </aside>
    <div class="conversation">
    <header v-if="peer" class="chat-header">
      <span class="chat-avatar"><img v-if="profile?.photo" :src="profile.photo" alt=""><span v-else>{{ avatarLetter(person?.name || peer) }}</span></span>
      <div><h2>{{ person?.name || peer }}</h2><p v-if="person?.position" class="mini">{{ person.position }}</p></div>
      <button v-if="person" class="btn slim ghost colleague-profile" type="button" :aria-expanded="showProfile" @click="toggleProfile">
        <CircleUserRound :size="18" aria-hidden="true" /> Профиль
      </button>
    </header>
    <section v-if="showProfile" class="colleague-details" aria-label="Профиль коллеги">
      <dl v-if="profile">
        <div v-for="(label, field) in profileFields" v-show="profile[field]" :key="field">
          <dt>{{ label }}</dt><dd>{{ profile[field] }}</dd>
        </div>
      </dl>
      <p v-else class="mini">Загрузка профиля…</p>
    </section>
    <p v-else class="mini">Выберите коллегу, чтобы открыть переписку.</p>
    <div v-if="peer" ref="transcript" class="transcript" aria-label="История переписки">
      <p v-if="loading" class="mini">Загрузка переписки…</p>
      <p v-else-if="!history.length" class="mini">Сообщений пока нет.</p>
      <button v-if="history.length === 100 && moreHistory" type="button" class="btn slim ghost"
        :disabled="loadingEarlier" @click="loadEarlier">Загрузить предыдущие</button>
      <article v-for="message in [...earlier, ...history]" :key="message.id" class="bubble" :class="{ own: message.sender === ui.login }">
        <EmployeeAttachment v-if="message.attachment" :id="message.id" :kind="message.attachment" />
        <div v-if="message.body">{{ message.body }}</div>
        <small>{{ date.format(new Date(message.createdAt)) }}</small>
      </article>
    </div>
    <section v-if="draftFile" class="attachment-preview" aria-label="Вложение перед отправкой">
      <img v-if="draftKind === 'photo'" :src="previewUrl" alt="Предпросмотр фото">
      <audio v-else :src="previewUrl" controls aria-label="Предпросмотр голосового"></audio>
      <div class="actionbar">
        <button type="button" class="btn primary slim" :disabled="busy" @click="sendAttachment">Отправить вложение</button>
        <button type="button" class="btn slim ghost" :disabled="busy" @click="clearAttachment"><X :size="15" aria-hidden="true" /> Убрать</button>
      </div>
    </section>
    <form v-if="person" class="composer" @submit.prevent="send">
      <textarea v-model="text" class="input" rows="2" maxlength="4000" aria-label="Текст сообщения" placeholder="Написать сообщение…" :disabled="busy"></textarea>
      <div class="composer-actions">
      <input ref="photoInput" type="file" accept="image/jpeg,image/png,image/webp" hidden @change="choosePhoto">
      <button type="button" class="btn slim ghost" :disabled="busy || recording || requestingMic" @click="photoInput?.click()"><Camera :size="17" aria-hidden="true" /> Фото</button>
      <button v-if="recording" type="button" class="btn slim danger-text" @click="stopRecording"><Square :size="15" aria-hidden="true" /> Остановить запись</button>
      <button v-else type="button" class="btn slim ghost" :disabled="busy || requestingMic" @click="startRecording"><Mic :size="17" aria-hidden="true" /> Голосовое</button>
      <button class="btn primary" type="submit" :disabled="busy || !text.trim()"><Send :size="16" aria-hidden="true" /> Отправить</button>
      </div>
    </form>
    <p v-if="error" class="danger-text" role="alert">{{ error }}</p>
    </div>
  </div>
</template>

<style scoped>
.employee-chat { display: grid; grid-template-columns: minmax(160px, 230px) minmax(0, 1fr); gap: 16px; }
.colleague-list, .conversation { min-width: 0; display: grid; gap: 8px; align-content: start; }
.colleague-list { max-height: 60vh; overflow: auto; }
.colleague { display: flex; align-items: center; gap: 9px; text-align: start; border: 0; border-radius: 9px; padding: 8px; color: var(--ink); background: var(--surface-soft); }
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
.composer-actions { display: flex; flex-wrap: wrap; gap: 7px; align-items: center; }
.composer-actions .primary { margin-inline-start: auto; }
.composer button { display: inline-flex; gap: 6px; align-items: center; }
.colleague-text { display: grid; min-width: 0; overflow-wrap: anywhere; }
.colleague-text small { color: var(--muted); }
.chat-avatar { width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center; overflow: hidden; flex: none; background: var(--accent-soft); color: var(--accent-ink); font-weight: 700; }
.chat-avatar img { width: 100%; height: 100%; object-fit: cover; }
.chat-header { display: flex; gap: 10px; align-items: center; padding: 8px 0 12px; border-bottom: 1px solid var(--border); }
.chat-header p { margin: 0; }
.colleague-profile { margin-inline-start: auto; display: inline-flex; align-items: center; gap: 5px; }
.colleague-details, .attachment-preview { padding: 12px; border: 1px solid var(--border); border-radius: 12px; }
.colleague-details dl { display: grid; grid-template-columns: repeat(auto-fit,minmax(130px,1fr)); gap: 8px; margin: 0; }
.colleague-details dt { font-size: 11px; color: var(--muted); }
.colleague-details dd { margin: 0; overflow-wrap: anywhere; }
.attachment-preview img { max-width: 100%; max-height: 165px; border-radius: 8px; }
.attachment-preview audio { max-width: 100%; }
.attachment-preview .actionbar { margin-top: 6px; }

</style>
