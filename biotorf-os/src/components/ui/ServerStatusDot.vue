<script setup>
defineProps({ online: Boolean });
</script>

<template>
  <span class="server-status-dot" :class="{ online }" role="img"
    :aria-label="online ? 'Сервер отвечает' : 'Сервер недоступен'"
    :title="online ? 'Сервер отвечает' : 'Сервер недоступен'" />
</template>

<style scoped>
.server-status-dot {
  display: inline-block;
  flex: none;
  width: 7px;
  height: 7px;
  margin-inline-start: 7px;
  border-radius: 50%;
  background: #89939d;
  vertical-align: middle;
}
.server-status-dot.online { background: #3ca963; }
</style>
