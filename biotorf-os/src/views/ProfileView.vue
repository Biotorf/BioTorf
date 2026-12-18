<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { LogOut, MessageCircle, UserRound, ContactRound } from 'lucide-vue-next';
import ProfileModal from '@/components/auth/ProfileModal.vue';
import EmployeeMessages from '@/components/auth/EmployeeMessages.vue';
import { useUiStore } from '@/stores/ui';

const ui = useUiStore();
const tab = ref('details');
const peer = ref('');
function readRoute() {
  const params = new URLSearchParams(location.hash.split('?')[1]);
  tab.value = params.get('tab') === 'messages' ? 'messages' : 'details';
  peer.value = params.get('peer') || '';
}
readRoute();
onMounted(() => window.addEventListener('hashchange', readRoute));
onBeforeUnmount(() => window.removeEventListener('hashchange', readRoute));
</script>

<template>
  <div class="profile-page">
    <div class="profile-banner">
      <span class="profile-banner-icon"><ContactRound :size="27" aria-hidden="true" /></span>
      <div class="profile-title">
        <h1>Личный профиль</h1>
        <p class="subtitle">Рабочие контакты, фото и переписка с коллегами</p>
      </div>
      <button type="button" class="btn slim ghost logout" @click="ui.logoutEverywhere()">
        <LogOut :size="17" aria-hidden="true" /> Выйти из аккаунта
      </button>
    </div>
    <nav class="actionbar profile-nav" aria-label="Разделы личного профиля">
      <button type="button" class="btn slim" :class="{ primary: tab === 'details' }" :aria-pressed="tab === 'details'" @click="ui.go('profile')">
        <UserRound :size="17" aria-hidden="true" /> Мои данные
      </button>
      <button type="button" class="btn slim" :class="{ primary: tab === 'messages' }" :aria-pressed="tab === 'messages'" @click="ui.openEmployeeMessages()">
        <MessageCircle :size="17" aria-hidden="true" /> Переписка
      </button>
    </nav>
    <section v-show="tab === 'details'" class="panel profile-details" aria-label="Мои данные">
      <ProfileModal />
    </section>
    <section v-if="tab === 'messages'" class="panel profile-messenger" aria-label="Переписка с коллегами">
      <EmployeeMessages :key="peer" :initial-peer="peer" />
    </section>
  </div>
</template>

<style scoped>
.profile-page { max-width: 1220px; margin-inline: auto; }
.profile-banner { display:flex; align-items:center; gap:14px; padding:16px 19px; margin-bottom:13px; border:1px solid var(--border); border-radius:17px; background:linear-gradient(115deg,var(--accent-soft),var(--panel) 70%); }
.profile-banner-icon { display:grid; place-items:center; width:51px; height:51px; border-radius:15px; background:var(--panel); color:var(--accent-ink); flex:none; }
.profile-title { flex:1; min-width:0; }
.profile-title h1,.profile-title p { margin:0; }
.profile-nav { gap:3px; width:fit-content; padding:3px; border-radius:10px; background:var(--surface-soft); margin-bottom:13px; }
.profile-nav button, .logout { display:inline-flex; gap:7px; align-items:center; }
.profile-nav button { border-color:transparent; }
.profile-details { padding:18px; }
.profile-messenger { padding:0; overflow:hidden; }
@media (max-width:550px) {
  .profile-banner { padding:10px; gap:8px; flex-wrap:wrap; }
  .profile-title h1 { font-size:21px; }
  .profile-banner-icon { width:42px; height:42px; }
  .profile-banner .logout { margin-inline-start:auto; }
}
</style>
