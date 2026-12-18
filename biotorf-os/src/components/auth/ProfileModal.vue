<script setup>
// Модалка «Профиль сотрудника»: данные заполняет сам сотрудник.
import { ref, onMounted } from 'vue';
import { MessageCircle, Shield } from 'lucide-vue-next';
import { authState, getMyProfile, saveMyProfile, changeMyPassword } from '@/api/authClient';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const loading = ref(true);
const saving = ref(false);
const error = ref('');
const saved = ref(false);
const p = ref({ name: '', position: '', phone: '', email: '', note: '' });
const role = ref(''); const roleName = ref(''); const loginName = ref('');

// смена пароля
const showPass = ref(false);
const oldPass = ref(''); const newPass = ref(''); const newPass2 = ref('');
const passMsg = ref('');

onMounted(async () => {
  try {
    const me = await getMyProfile();
    p.value = { name: me.name || '', position: me.position || '', phone: me.phone || '', email: me.email || '', note: me.note || '' };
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
    <template v-else>
      <div class="head">
        <div class="avatar">{{ (p.name || loginName || '?')[0].toUpperCase() }}</div>
        <div>
          <b>{{ p.name || loginName }}</b>
          <div v-if="p.position">{{ p.position }}</div>
          <div class="muted">{{ roleName }} · {{ loginName }}</div>
        </div>
      </div>

      <button v-if="authState.token && role !== 'pending'" type="button" class="btn messages" @click="ui.openEmployeeMessages()">
        <MessageCircle :size="18" aria-hidden="true" /> Переписка с коллегами
      </button>
      <form class="profile-fields" @submit.prevent="save">
      <label class="fl">Имя<input v-model="p.name" class="input" placeholder="Иван Петров" /></label>
      <label class="fl">Должность<input v-model="p.position" class="input" placeholder="Агроном-консультант" /></label>
      <label class="fl">Телефон<input v-model="p.phone" class="input" placeholder="+7 900 000-00-00" /></label>
      <label class="fl">E-mail<input v-model="p.email" class="input" placeholder="name@biotorf.ru" /></label>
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
    </template>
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
.messages{align-self:flex-start}
.profile-fields{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:10px}
.full{grid-column:1/-1}
@media(max-width:450px){.profile-fields{grid-template-columns:1fr}}
</style>
