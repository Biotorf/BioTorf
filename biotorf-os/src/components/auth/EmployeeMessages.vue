<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { ArrowLeft, Camera, Check, CheckCheck, CircleUserRound, MessageCircle, Mic, Pencil, Search, Send, Square, Trash2, Video, X } from 'lucide-vue-next';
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
  )).sort((a, b) => String(b.latestAt || '').localeCompare(String(a.latestAt || '')) || a.name.localeCompare(b.name, 'ru'));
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
function openProfile() {
  if (peer.value) ui.openModal('Профиль коллеги', () => import('./ColleagueProfile.vue'), {
    login: peer.value, name: person.value?.name || peer.value,
  });
}
const avatarLetter = (name) => String(name || '?').trim().slice(0, 1).toUpperCase();
const chatTime = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit' });
const chatDay = new Intl.DateTimeFormat('ru-RU', { day: 'numeric', month: 'long', year: 'numeric' });
const allMessages = computed(() => [...earlier.value, ...history.value]);
const dayLabel = (stamp) => chatDay.format(new Date(stamp));
const attachmentNames = { photo: 'Фото', voice: 'Голосовое сообщение', video: 'Видео' };
const preview = (item) => attachmentNames[item.attachment] || item.preview || item.position || 'Начать переписку';

const photoInput = ref(null);
const videoInput = ref(null);
const refreshingError = ref('');
const directoryError = ref('');
const editingId = ref('');
const editText = ref('');
const secondsRecorded = ref(0);
const levels = ref(Array(14).fill(0));
let meterTimer;
let audioContext;

function startMeter(input) {
  secondsRecorded.value = 0;
  levels.value = Array(14).fill(0);
  const started = Date.now();
  let analyser;
  let samples;
  try {
    audioContext = new AudioContext();
    analyser = audioContext.createAnalyser();
    analyser.fftSize = 512;
    audioContext.createMediaStreamSource(input).connect(analyser);
    samples = new Uint8Array(analyser.fftSize);
  } catch { /* The timer remains available when Web Audio is unavailable. */ }
  meterTimer = setInterval(() => {
    secondsRecorded.value = Math.floor((Date.now() - started) / 1000);
    if (!analyser) return;
    analyser.getByteTimeDomainData(samples);
    const amplitude = samples.reduce((max, sample) => Math.max(max, Math.abs(sample - 128)), 0);
    levels.value = [...levels.value.slice(1), Math.min(1, amplitude / 45)];
  }, 90);
}

function displayFailure(failure, fallback) {
  return failure instanceof TypeError || failure?.name === 'TimeoutError' ? fallback : failure.message || fallback;
}

function startEdit(message) {
  editingId.value = message.id;
  editText.value = message.body;
  error.value = '';
}

async function applyEdit() {
  if (busy.value || !editText.value.trim()) return;
  busy.value = true;
  error.value = '';
  try {
    const id = editingId.value;
    const body = editText.value.trim();
    await employeeMessagesApi.edit(id, body);
    for (const list of [history.value, earlier.value]) {
      const row = list.find((message) => message.id === id);
      if (row) Object.assign(row, { body, editedAt: new Date().toISOString() });
    }
    editingId.value = '';
    await refresh();
    refreshPeople();
  } catch (failure) {
    error.value = displayFailure(failure, 'Не удалось сохранить правку. Проверьте соединение.');
  } finally { busy.value = false; }
}

async function removeMessage(id) {
  if (busy.value || !window.confirm('Удалить сообщение у обоих участников?')) return;
  busy.value = true;
  error.value = '';
  try {
    await employeeMessagesApi.remove(id);
    history.value = history.value.filter((message) => message.id !== id);
    earlier.value = earlier.value.filter((message) => message.id !== id);
    if (editingId.value === id) editingId.value = '';
    await refresh();
    refreshPeople();
  } catch (failure) {
    error.value = displayFailure(failure, 'Не удалось удалить сообщение. Проверьте соединение.');
  } finally { busy.value = false; }
}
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
  const limit = kind === 'video' ? 20 : 8;
  if (file.size > limit * 1024 * 1024) {
    error.value = `Вложение должно весить до ${limit} МБ.`;
    return;
  }
  draftFile.value = file;
  draftKind.value = kind;
  previewUrl.value = URL.createObjectURL(file);
}

function chooseFile(event, kind) {
  error.value = '';
  setAttachment(event.target.files[0], kind);
  event.target.value = '';
}

function stopRecording() {
  clearTimeout(recordingTimeout);
  clearInterval(meterTimer);
  audioContext?.close().catch(() => {});
  audioContext = null;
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
    startMeter(stream);
    recordingTimeout = setTimeout(stopRecording, 120000);
  } catch {
    stopRecording();
    error.value = 'Не удалось включить микрофон. Проверьте разрешение на запись звука.';
  } finally {
    requestingMic.value = false;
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
    refreshPeople();
  } catch (failure) {
    error.value = displayFailure(failure, 'Не удалось отправить вложение. Проверьте соединение.');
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
    refreshingError.value = '';
    if (changed) {
      await nextTick();
      if (transcript.value) transcript.value.scrollTop = transcript.value.scrollHeight;
    }
    const ids = rows.filter((row) => row.recipient === ui.login && !row.readAt).map((row) => row.id);
    if (ids.length && version === requestVersion) {
      try {
        await employeeMessagesApi.read(who, ids);
        window.dispatchEvent(new Event('biotorf-employee-messages'));
        refreshPeople();
      } catch { /* The next chat refresh retries acknowledgement. */ }
    }
  } catch (failure) {
    if (version === requestVersion) refreshingError.value = 'Связь с чатом прервалась. Обновим автоматически.';
  } finally {
    if (version === requestVersion) loading.value = false;
  }
}

watch(peer, () => {
  requestVersion += 1;
  stopRecording();
  clearAttachment();
  history.value = [];
  earlier.value = [];
  moreHistory.value = true;
  text.value = '';
  error.value = '';
  refreshingError.value = '';
  editingId.value = '';
  loading.value = Boolean(peer.value);
  refresh();
}, { immediate: true });

async function refreshPeople() {
  try {
    people.value = await employeeMessagesApi.people();
    directoryError.value = '';
  } catch {
    if (!people.value.length) directoryError.value = 'Не удалось обновить список коллег.';
  }
}
onMounted(() => {
  timer = setInterval(() => { refresh(); refreshPeople(); }, 12000);
  refreshPeople();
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
      await employeeMessagesApi.read(who, unread).catch(() => {});
      window.dispatchEvent(new Event('biotorf-employee-messages'));
    }
  } catch (failure) {
    if (peer.value === who) error.value = displayFailure(failure, 'Не удалось загрузить предыдущие сообщения.');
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
    refreshPeople();
  } catch (failure) {
    error.value = displayFailure(failure, 'Не удалось отправить сообщение. Проверьте соединение.');
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="employee-chat" :class="{ 'has-peer': peer }">
    <aside class="colleague-list" aria-label="Коллеги">
      <header><MessageCircle :size="19" aria-hidden="true" /><h2>Диалоги</h2></header>
      <label class="chat-search"><Search :size="16" aria-hidden="true" />
        <input v-model="search" class="input" type="search" aria-label="Поиск коллег" placeholder="Поиск коллег">
      </label>
      <p v-if="directoryError" class="mini" role="status">{{ directoryError }}</p>
      <p v-else-if="!colleagues.length" class="mini">Коллеги не найдены.</p>
      <button v-for="item in colleagues" :key="item.login" type="button" class="colleague"
        :aria-pressed="peer === item.login" :disabled="busy || recording || requestingMic" @click="peer = item.login">
        <span class="chat-avatar" aria-hidden="true">{{ avatarLetter(item.name) }}</span>
        <span class="colleague-text"><strong>{{ item.name }}</strong><small>{{ preview(item) }}</small></span>
        <span class="chat-meta"><small v-if="item.latestAt">{{ chatTime.format(new Date(item.latestAt)) }}</small>
          <b v-if="item.unread" class="chat-unread">{{ item.unread }}</b></span>
      </button>
    </aside>
    <div class="conversation">
    <header v-if="peer" class="chat-header">
      <button type="button" class="btn slim ghost chat-back" aria-label="К диалогам" :disabled="busy || recording || requestingMic" @click="peer = ''">
        <ArrowLeft :size="18" aria-hidden="true" />
      </button>
      <button class="chat-person" type="button" @click="openProfile">
        <span class="chat-avatar">{{ avatarLetter(person?.name || peer) }}</span>
        <span><strong>{{ person?.name || peer }}</strong><small>{{ person?.position || 'Сотрудник BioTorf' }}</small></span>
      </button>
      <button class="btn slim ghost colleague-profile" type="button" @click="openProfile">
        <CircleUserRound :size="18" aria-hidden="true" /> Профиль
      </button>
    </header>
    <div v-else class="chat-empty"><MessageCircle :size="32" aria-hidden="true" /><h2>Выберите диалог</h2><p>Найдите коллегу слева, чтобы начать переписку.</p></div>
    <p v-if="refreshingError" class="chat-status mini" role="status">{{ refreshingError }}</p>
    <div v-if="peer" ref="transcript" class="transcript" aria-label="История переписки">
      <p v-if="loading" class="mini">Загрузка переписки…</p>
      <p v-else-if="!history.length" class="mini">Сообщений пока нет.</p>
      <button v-if="history.length === 100 && moreHistory" type="button" class="btn slim ghost"
        :disabled="loadingEarlier" @click="loadEarlier">Загрузить предыдущие</button>
      <template v-for="(message, index) in allMessages" :key="message.id">
        <div v-if="!index || dayLabel(allMessages[index - 1].createdAt) !== dayLabel(message.createdAt)" class="chat-day">{{ dayLabel(message.createdAt) }}</div>
        <article class="bubble" :class="{ own: message.sender === ui.login }">
          <EmployeeAttachment v-if="message.attachment" :id="message.id" :kind="message.attachment" />
          <form v-if="editingId === message.id" class="edit-message" @submit.prevent="applyEdit">
            <textarea v-model="editText" class="input" aria-label="Изменить сообщение" maxlength="4000" rows="2"></textarea>
            <div class="actionbar">
              <button type="submit" class="btn slim primary" :disabled="busy || !editText.trim()">Сохранить</button>
              <button type="button" class="btn slim ghost" :disabled="busy" @click="editingId = ''">Отмена</button>
            </div>
          </form>
          <div v-else-if="message.body">{{ message.body }}</div>
          <small>
            <template v-if="message.sender === ui.login && editingId !== message.id">
              <button v-if="message.body" type="button" class="bubble-action" aria-label="Редактировать сообщение" title="Редактировать" :disabled="busy" @click="startEdit(message)"><Pencil :size="13" aria-hidden="true" /></button>
              <button type="button" class="bubble-action" aria-label="Удалить сообщение" title="Удалить" :disabled="busy" @click="removeMessage(message.id)"><Trash2 :size="13" aria-hidden="true" /></button>
            </template>
            <span v-if="message.editedAt">изменено</span>
            {{ chatTime.format(new Date(message.createdAt)) }}
            <component v-if="message.sender === ui.login" :is="message.readAt ? CheckCheck : Check"
              :size="14" :aria-label="message.readAt ? 'Прочитано' : 'Отправлено'" role="img" />
          </small>
        </article>
      </template>
    </div>
    <section v-if="draftFile" class="attachment-preview" aria-label="Вложение перед отправкой">
      <img v-if="draftKind === 'photo'" :src="previewUrl" alt="Предпросмотр фото">
      <video v-else-if="draftKind === 'video'" :src="previewUrl" controls playsinline preload="metadata" aria-label="Предпросмотр видео"></video>
      <audio v-else :src="previewUrl" controls aria-label="Предпросмотр голосового"></audio>
      <div class="actionbar">
        <button type="button" class="btn primary slim" :disabled="busy" @click="sendAttachment">Отправить вложение</button>
        <button type="button" class="btn slim ghost" :disabled="busy" @click="clearAttachment"><X :size="15" aria-hidden="true" /> Убрать</button>
      </div>
    </section>
    <div v-if="recording" class="record-meter" role="status">
      <span class="record-dot" aria-hidden="true"></span>
      <span>Запись · {{ Math.floor(secondsRecorded / 60) }}:{{ String(secondsRecorded % 60).padStart(2, '0') }}</span>
      <span class="record-bars" aria-hidden="true"><i v-for="(level, index) in levels" :key="index" :style="{ height: (4 + level * 20) + 'px' }"></i></span>
    </div>
    <form v-if="person" class="composer" @submit.prevent="send">
      <textarea v-model="text" class="input" rows="2" maxlength="4000" aria-label="Текст сообщения" placeholder="Написать сообщение…" :disabled="busy" @keydown.enter.exact.prevent="send"></textarea>
      <div class="composer-actions">
      <input ref="photoInput" type="file" accept="image/jpeg,image/png,image/webp" hidden @change="chooseFile($event, 'photo')">
      <button type="button" class="btn slim ghost" :disabled="busy || recording || requestingMic" @click="photoInput?.click()"><Camera :size="17" aria-hidden="true" /> Фото</button>
      <input ref="videoInput" type="file" accept="video/mp4,video/webm" hidden @change="chooseFile($event, 'video')">
      <button type="button" class="btn slim ghost" :disabled="busy || recording || requestingMic" @click="videoInput?.click()"><Video :size="17" aria-hidden="true" /> Видео</button>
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
.employee-chat { display:grid; grid-template-columns:minmax(210px, 29%) minmax(0, 1fr); height:clamp(480px, 72dvh, 810px); overflow:hidden; }
.colleague-list { overflow:auto; padding:12px; border-inline-end:1px solid var(--border); background:var(--panel); }
.colleague-list header { display:flex; align-items:center; gap:8px; margin:3px 4px 12px; }
.chat-search { display:flex; align-items:center; gap:7px; color:var(--muted); margin:0 0 9px; }
.chat-search .input { padding:7px 8px; width:100%; }
.colleague { display:grid; grid-template-columns:36px minmax(0,1fr) auto; align-items:center; width:100%; gap:9px; padding:8px; margin:2px 0; border:0; border-radius:10px; background:transparent; color:var(--ink); text-align:start; }
.colleague:hover { background:var(--surface-hover); }
.colleague[aria-pressed="true"] { background:var(--accent-soft); color:var(--accent-ink); }
.colleague-text { min-width:0; display:grid; gap:3px; }
.colleague-text :is(strong,small) { overflow:hidden; white-space:nowrap; text-overflow:ellipsis; }
.colleague-text small,.chat-meta small,.chat-person small { color:var(--muted); display:block; font-size:11px; }
.chat-meta { display:grid; justify-items:end; gap:2px; }
.chat-unread { font-size:10px; border-radius:20px; padding:0 5px; background:var(--primary); color:var(--primary-ink); }
.chat-avatar { width:36px; height:36px; border-radius:50%; display:grid; place-items:center; flex:none; background:var(--accent-soft); color:var(--accent-ink); font-weight:700; }
.conversation { display:flex; flex-direction:column; min-height:0; min-width:0; }
.chat-header { display:flex; align-items:center; gap:8px; padding:9px 13px; border-bottom:1px solid var(--border); background:var(--panel); }
.chat-person { display:flex; align-items:center; gap:9px; color:var(--ink); min-width:0; border:0; background:transparent; text-align:start; padding:2px; }
.colleague-profile { margin-inline-start:auto; display:flex; align-items:center; gap:4px; white-space:nowrap; }
.chat-back { display:none; }
.transcript,.chat-empty { flex:1; min-height:0; background-color:var(--surface-soft); background-image:radial-gradient(var(--border) .75px, transparent .75px); background-size:17px 17px; }
.chat-empty { display:grid; gap:8px; place-content:center; justify-items:center; text-align:center; color:var(--muted); padding:16px; }
.transcript { display:flex; flex-direction:column; gap:7px; overflow:auto; padding:14px clamp(10px,4vw,36px); }
.chat-day { align-self:center; font-size:11px; font-weight:650; color:var(--muted); background:var(--panel); padding:3px 10px; border-radius:20px; }
.bubble { align-self:flex-start; background:var(--panel); border:1px solid var(--border); border-radius:14px 14px 14px 4px; padding:7px 10px; max-width:85%; white-space:pre-wrap; overflow-wrap:anywhere; }
.bubble.own { align-self:flex-end; background:var(--accent-soft); border-color:var(--accent-border); border-radius:14px 14px 4px 14px; }
.bubble small { display:flex; align-items:center; justify-content:flex-end; gap:4px; margin-top:3px; color:var(--muted); font-size:10px; }
.composer { display:flex; gap:8px; align-items:end; padding:9px; background:var(--panel); border-top:1px solid var(--border); }
.composer textarea { flex:1; min-width:0; resize:vertical; }
.composer-actions { display:flex; flex-wrap:wrap; gap:4px; }
.composer button { display:inline-flex; align-items:center; gap:4px; }
.attachment-preview { padding:9px; border-top:1px solid var(--border); }
.attachment-preview img { max-width:100%; max-height:130px; border-radius:8px; }
.attachment-preview audio { max-width:100%; }
@media (max-width: 650px) {
  .employee-chat { grid-template-columns:1fr; height:clamp(435px,69dvh,700px); }
  .employee-chat:not(.has-peer) .conversation,.has-peer .colleague-list { display:none; }
  .chat-back { display:inline-grid; place-items:center; }
  .composer { flex-direction:column; align-items:stretch; }
  .composer-actions .primary { margin-inline-start:auto; }
}
.bubble-action { border:0; background:none; color:var(--muted); display:inline-grid; place-items:center; min-width:22px; min-height:22px; border-radius:5px; }
.bubble-action:hover { background:var(--surface-hover); color:var(--ink); }
.edit-message { width:min(340px,65vw); display:grid; gap:5px; }
.chat-status { margin:0; padding:4px 12px; }
.attachment-preview video { max-width:100%; max-height:130px; }
.record-meter { display:flex; align-items:center; gap:8px; padding:7px 12px; font-size:12px; color:var(--danger-ink); background:var(--danger-soft); }
.record-dot { background:currentColor; width:8px; height:8px; border-radius:50%; animation:pulse 1.1s ease-in-out infinite alternate; }
.record-bars { display:flex; align-items:center; gap:2px; height:24px; }
.record-bars i { width:3px; border-radius:4px; background:currentColor; transition:height .09s linear; }
@keyframes pulse { from { opacity:.4; } to { opacity:1; } }
@media(prefers-reduced-motion:reduce) { .record-dot { animation:none; } .record-bars i { transition:none; } }
</style>
