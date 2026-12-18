<script setup>
// Модалка «Профиль сотрудника»: данные заполняет сам сотрудник.
import { ref, onMounted } from 'vue';
import { Camera, Shield } from 'lucide-vue-next';
import { authState, getMyProfile, saveMyProfile, changeMyPassword, uploadMyPhoto, deleteMyPhoto } from '@/api/authClient';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const loading = ref(true);
const saving = ref(false);
const error = ref('');
const saved = ref(false);
const fields = ['name', 'position', 'phone', 'email', 'note', 'department', 'location', 'telegram', 'extension', 'workHours'];
const p = ref(Object.fromEntries(fields.map((key) => [key, ''])));
const photo = ref('');
const photoBusy = ref(false);
const photoError = ref('');

async function changePhoto(event) {
  const file = event.target.files[0];
  event.target.value = '';
  if (!file || photoBusy.value) return;
  photoBusy.value = true;
  photoError.value = '';
  try {
    photo.value = (await uploadMyPhoto(file)).photo;
  } catch (failure) {
    photoError.value = failure.message;
  } finally { photoBusy.value = false; }
}

async function clearPhoto() {
  photoBusy.value = true;
  photoError.value = '';
  try {
    await deleteMyPhoto();
    photo.value = '';
  } catch (failure) {
    photoError.value = failure.message;
  } finally { photoBusy.value = false; }
}
const role = ref(''); const roleName = ref(''); const loginName = ref('');

// смена пароля
const showPass = ref(false);
const oldPass = ref(''); const newPass = ref(''); const newPass2 = ref('');
const passMsg = ref('');

onMounted(async () => {
  try {
    const me = await getMyProfile();
    p.value = Object.fromEntries(fields.map((key) => [key, me[key] || '']));
    photo.value = me.photo || '';
    role.value = me.role; roleName.value = me.roleName || ''; loginName.value = me.login || ui.login || '';
  } catch (e) { error.value = e.message || 'Не удалось загрузить профиль'; }
  finally { loading.value = false; }
});

async function save() {
  saving.value = true; error.value = ''; saved.value = false;
  try {
    const res = await saveMyProfile(p.value);
    // обновляем имя в сессии, чтобы мини-профиль показал актуальные данные
    if (res?.name && authState.user) {
      authState.user.name = res.name;
      ui.applySession(authState.user);
    }
    saved.value = true;
  } catch (e) { error.value = e.message || 'Сервер недоступен'; }
  finally { saving.value = false; }
}

async function changePass() {
  passMsg.value = '';
  if (newPass.value !== newPass2.value) { passMsg.value = 'Новые пароли не совпадают'; return; }
  try {
    await changeMyPassword(oldPass.value, newPass.value);
    passMsg.value = 'Пароль изменён — войдите заново.';
    setTimeout(() => ui.logoutEverywhere?.(), 1500);
  } catch (e) { passMsg.value = e.message || 'Ошибка'; }
}
</script>

<template>
  <div class="profile">
    <div v-if="loading" class="muted">Загрузка…</div>
    <div v-else class="profile-layout">
      <aside class="profile-identity">
      <div class="head">
        <div class="avatar"><img v-if="photo" :src="photo" alt="Фото профиля"><span v-else>{{ (p.name || loginName || '?')[0].toUpperCase() }}</span></div>
        <div>
          <b>{{ p.name || loginName }}</b>
          <div v-if="p.position">{{ p.position }}</div>
          <div class="muted">{{ roleName }} · {{ loginName }}</div>
        </div>
      </div>

      <div class="row photo-actions">
        <label class="btn slim photo-upload">
          <Camera :size="16" aria-hidden="true" /> {{ photo ? 'Заменить фото' : 'Добавить фото' }}
          <input type="file" accept="image/jpeg,image/png,image/webp" :disabled="photoBusy" @change="changePhoto">
        </label>
        <button v-if="photo" type="button" class="btn slim ghost" :disabled="photoBusy" @click="clearPhoto">Удалить фото</button>
      </div>
      <p v-if="photoError" class="msg err" role="alert">{{ photoError }}</p>
      </aside>
      <div class="profile-main">
      <h2>Рабочие данные</h2>
      <form class="profile-fields" @submit.prevent="save">
      <label class="fl">Имя<input v-model="p.name" class="input" placeholder="Иван Петров" /></label>
      <label class="fl">Должность<input v-model="p.position" class="input" placeholder="Агроном-консультант" /></label>
      <label class="fl">Телефон<input v-model="p.phone" class="input" placeholder="+7 900 000-00-00" /></label>
      <label class="fl">E-mail<input v-model="p.email" class="input" placeholder="name@biotorf.ru" /></label>
      <label class="fl">Отдел<input v-model="p.department" class="input" maxlength="100" /></label>
      <label class="fl">Офис / город<input v-model="p.location" class="input" maxlength="100" /></label>
      <label class="fl">Telegram<input v-model="p.telegram" class="input" maxlength="80" placeholder="@username" /></label>
      <label class="fl">Добавочный номер<input v-model="p.extension" class="input" maxlength="24" /></label>
      <label class="fl full">Рабочие часы<input v-model="p.workHours" class="input" maxlength="100" placeholder="Пн–Пт, 09:00–18:00" /></label>
      <label class="fl full">О себе / заметки<textarea v-model="p.note" class="input" rows="3" placeholder="Регион, специализация…"></textarea></label>

      <p v-if="error" class="msg err full" role="alert">{{ error }}</p>
      <p v-if="saved" class="msg ok full" role="status">Профиль сохранён ✓</p>
      <p v-if="role === 'pending'" class="msg wait full">
        ⏳ Учётная запись ожидает подтверждения роли генеральным директором.
        Данные профиля видны директору в разделе «Сотрудники» — после выдачи роли
        откроется доступ к системе.
      </p>

      <div class="row full">
        <button class="btn primary" type="submit" :disabled="saving">{{ saving ? 'Сохранение…' : 'Сохранить' }}</button>
        <button class="btn ghost slim" type="button" @click="showPass = !showPass"><Shield :size="15" aria-hidden="true" /> {{ showPass ? 'Отменить' : 'Сменить пароль' }}</button>
      </div>
      </form>

      <div v-if="showPass" class="passbox">
        <label class="fl">Текущий пароль<input v-model="oldPass" type="password" class="input" autocomplete="current-password" /></label>
        <label class="fl">Новый пароль (от 8 символов)<input v-model="newPass" type="password" class="input" autocomplete="new-password" /></label>
        <label class="fl">Повторите новый<input v-model="newPass2" type="password" class="input" autocomplete="new-password" /></label>
        <p v-if="passMsg" class="msg">{{ passMsg }}</p>
        <button class="btn primary slim" @click="changePass">Сменить пароль</button>
      </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.profile{display:flex;flex-direction:column;gap:14px;min-width:0}
.head{display:flex;align-items:center;gap:13px;padding:14px;background:var(--surface-soft);border-radius:14px}
.avatar{width:52px;height:52px;flex:none;border-radius:14px;background:var(--accent-soft);color:var(--accent-ink);display:grid;place-items:center;font-size:19px;font-weight:700}
.fl{display:flex;flex-direction:column;gap:4px;font-size:12px;color:var(--muted)}
.muted{color:var(--muted);font-size:12px}
.msg{font-size:12px;margin:0;padding:7px 10px;border-radius:8px;background:var(--warning-soft);border:1px solid var(--warning-border);color:var(--warning-ink)}
.msg.err{background:var(--danger-soft);border-color:var(--danger-border);color:var(--danger-ink)}
.msg.ok{background:var(--accent-soft);border-color:var(--accent-border);color:var(--accent-ink)}
.row{display:flex;gap:8px;align-items:center;margin-top:4px}
.passbox{display:flex;flex-direction:column;gap:8px;border-top:1px dashed #d8e2dc;padding-top:10px}
.head b{display:block;font-size:18px}
.messages,.row .ghost{display:inline-flex;align-items:center;gap:7px;justify-content:center}
.avatar{overflow:hidden}
.avatar img{width:100%;height:100%;object-fit:cover}
.photo-upload{position:relative;display:inline-flex;align-items:center;gap:7px;cursor:pointer}
.photo-upload input{position:absolute;inset:0;width:100%;opacity:0;cursor:pointer}
.photo-upload:focus-within{outline:2px solid var(--primary)}
.profile-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.full{grid-column:1/-1}
@media(max-width:450px){.profile-fields{grid-template-columns:1fr}}
.profile-layout{display:grid;grid-template-columns:minmax(155px,220px) minmax(0,1fr);gap:20px;align-items:start}
.profile-identity{padding:12px;border:1px solid var(--border);border-radius:14px;background:var(--surface-soft)}
.profile-identity .head{padding:8px;flex-direction:column;align-items:flex-start}
.profile-identity .avatar{width:72px;height:72px;border-radius:20px;font-size:26px}
.photo-actions{flex-wrap:wrap}
.profile-main h2{margin-bottom:13px}
@media(max-width:650px){.profile-layout{grid-template-columns:1fr}.profile-identity .head{flex-direction:row;align-items:center}}
</style>
