<script setup lang="ts">
import { t } from '../i18n'
defineProps<{ image: string }>()
</script>

<template>
  <section class="qr" aria-live="polite">
    <img :src="image" :alt="t('qr.alt')" width="200" height="200" />
    <div>
      <h2>{{ t('qr.title') }}</h2>
      <p>{{ t('qr.help') }}</p>
    </div>
  </section>
</template>

<style scoped>
.qr { display: flex; gap: 14px; align-items: center; margin: 12px 0; padding: 12px; background: var(--card); border-radius: 14px; box-shadow: var(--shadow); }
.qr img { width: 160px; height: 160px; flex: none; background: #fff; border-radius: 8px; image-rendering: pixelated; }
h2 { margin: 0 0 4px; font-size: 1rem; }
p { margin: 0; color: var(--muted); font-size: .9rem; }
@media (max-width: 420px) { .qr { flex-direction: column; text-align: center; } }
</style>
