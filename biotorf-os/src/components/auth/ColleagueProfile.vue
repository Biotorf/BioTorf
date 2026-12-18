<script setup>
import { onMounted, ref } from 'vue';
import { Building2, Clock3, Mail, MapPin, Phone } from 'lucide-vue-next';
import { employeeMessagesApi } from '@/api/crmClient';

const props = defineProps({ login: { type: String, required: true }, name: { type: String, default: '' } });
const profile = ref(null);
const loading = ref(false);
const error = ref('');
const fields = [
  ['department', 'Отдел', Building2], ['location', 'Офис / город', MapPin],
  ['phone', 'Рабочий телефон', Phone], ['extension', 'Добавочный', Phone],
  ['email', 'Почта', Mail], ['telegram', 'Telegram', Mail], ['workHours', 'Рабочие часы', Clock3],
];

async function load() {
  loading.value = true;
  error.value = '';
  try {
    profile.value = await employeeMessagesApi.profile(props.login);
  } catch (failure) {
    error.value = failure.message || 'Не удалось загрузить карточку сотрудника.';
  } finally { loading.value = false; }
}

onMounted(load);
</script>

<template>
  <div class="colleague-card">
    <header>
      <div class="avatar">
        <img v-if="profile?.photo" :src="profile.photo" alt="">
        <span v-else>{{ (profile?.name || name || login).slice(0, 1).toUpperCase() }}</span>
      </div>
      <div><h2>{{ profile?.name || name || login }}</h2><p>{{ profile?.position || '@' + login }}</p></div>
    </header>
    <p v-if="loading" role="status">Загрузка профиля…</p>
    <div v-else-if="error" role="alert">
      <p>{{ error }}</p><button class="btn slim" type="button" @click="load">Повторить</button>
    </div>
    <dl v-else-if="profile && fields.some(([key]) => profile[key])">
      <div v-for="[key, label, icon] in fields" v-show="profile[key]" :key="key">
        <component :is="icon" :size="17" aria-hidden="true" />
        <div><dt>{{ label }}</dt><dd>{{ profile[key] }}</dd></div>
      </div>
    </dl>
    <p v-else-if="profile" class="mini">Сотрудник пока не заполнил рабочие контакты.</p>
  </div>
</template>

<style scoped>
.colleague-card header { display:flex; align-items:center; gap:16px; padding:16px; background:var(--accent-soft); border-radius:14px; margin-bottom:16px; }
.colleague-card header p { margin:4px 0 0; color:var(--muted); }
.avatar { width:64px; height:64px; border-radius:18px; background:var(--primary); color:var(--primary-ink); display:grid; place-items:center; overflow:hidden; flex:none; font-size:26px; font-weight:750; }
.avatar img { width:100%; height:100%; object-fit:cover; }
dl { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:8px; margin:0; }
dl > div { display:flex; gap:9px; align-items:start; border:1px solid var(--border); border-radius:10px; padding:10px; }
dl svg { color:var(--accent-ink); flex:none; margin-top:3px; }
dt { color:var(--muted); font-size:11px; }
dd { margin:0; overflow-wrap:anywhere; }
</style>
