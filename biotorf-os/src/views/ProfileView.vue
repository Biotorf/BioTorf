<script setup>
import { onBeforeUnmount, onMounted, ref } from 'vue';
import { LogOut, MessageCircle, UserRound } from 'lucide-vue-next';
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
    <div class="pagehead">
      <div>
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
    <section v-if="tab === 'messages'" class="panel" aria-label="Переписка с коллегами">
      <EmployeeMessages :key="peer" :initial-peer="peer" />
    </section>
  </div>
</template>

<style scoped>
.profile-page { max-width: 1040px; }
.profile-nav { margin-bottom: 16px; }
.profile-nav button, .logout { display: inline-flex; gap: 7px; align-items: center; }
.profile-details { max-width: 760px; }
</style>
