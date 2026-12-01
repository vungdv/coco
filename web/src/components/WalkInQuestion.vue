<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import type { Existing, WalkInStep } from '../lib/walkIn'
import { t } from '../i18n'

// spec v3.2 N2, N4, N5: "is this the right customer?", or pick one of several.
defineProps<{ step: Extract<WalkInStep, { kind: 'confirm' | 'pick' }>; dateLabel: string }>()
const emit = defineEmits<{ choose: [order: Existing]; close: [] }>()
const sheet = ref<HTMLElement>()
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
onMounted(async () => { document.addEventListener('keydown', onKey); await nextTick(); sheet.value?.focus() })
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
</script>
<template>
  <div class="sheet-back" @click.self="emit('close')">
    <section ref="sheet" class="sheet" role="dialog" aria-modal="true" aria-labelledby="ask-title" tabindex="-1">
      <h2 id="ask-title" class="sheet-title">
        <template v-if="step.kind === 'pick'">{{ t('walkin.many') }}</template>
        <template v-else>{{ t(step.order.quantity > 0 ? 'walkin.exists' : 'walkin.existsCancelled',
          { name: step.order.customer_name, quantity: step.order.quantity }) }}</template>
      </h2>
      <p class="sheet-date">{{ dateLabel }}</p>
      <div v-if="step.kind === 'pick'" class="choices">
        <button v-for="o in step.orders" :key="o.id" type="button" class="btn ghost" @click="emit('choose', o)">
          {{ t('walkin.choice', { name: o.customer_name, quantity: o.quantity }) }}</button>
        <button type="button" class="btn ghost" @click="emit('close')">{{ t('walkin.again') }}</button>
      </div>
      <div v-else class="sheet-actions">
        <button type="button" class="btn ghost" @click="emit('close')">{{ t('walkin.again') }}</button>
        <button type="button" class="btn primary" @click="emit('choose', step.order)">{{ t('walkin.yes') }}</button>
      </div>
    </section>
  </div>
</template>
