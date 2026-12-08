<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue'
import { clampQuantity, MAX_QUANTITY } from '../lib/rowCommands'
import { cleanName } from '../lib/nameMatch'
import { t } from '../i18n'

// spec v3.2 F1, F2: the new order form. Its values survive a failed save (U4).
const props = defineProps<{ initialName: string; dateLabel: string; disabled: boolean; error?: string }>()
const emit = defineEmits<{ save: [name: string, quantity: number]; close: [] }>()
const name = ref(props.initialName)
const n = ref(1)
const ok = computed(() => !props.disabled && !!cleanName(name.value))
const sheet = ref<HTMLElement>()

const clamp = (v: number) => Math.max(1, clampQuantity(v))
const step = (d: number) => { n.value = clamp(n.value + d) }
function onInput(e: Event) { n.value = clamp(Number((e.target as HTMLInputElement).value)) }
function save() { if (ok.value) emit('save', name.value, n.value) }
const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') emit('close') }
onMounted(async () => { document.addEventListener('keydown', onKey); await nextTick(); sheet.value?.focus() })
onBeforeUnmount(() => document.removeEventListener('keydown', onKey))
</script>
<template>
  <div class="sheet-back" @click.self="emit('close')">
    <section ref="sheet" class="sheet" role="dialog" aria-modal="true" aria-labelledby="walkin-title" tabindex="-1">
      <h2 id="walkin-title" class="sheet-title">{{ t('walkin.title') }} <small>· {{ dateLabel }}</small></h2>
      <input v-model="name" class="name-input" type="text" maxlength="100" autocomplete="off"
        :aria-label="t('walkin.name')" :placeholder="t('walkin.name')" @keydown.enter="save" />
      <div class="stepper">
        <button type="button" class="step" :aria-label="t('row.less')" :disabled="n <= 1" @click="step(-1)">−</button>
        <input class="qty-input" type="number" inputmode="numeric" min="1" :max="MAX_QUANTITY"
          :aria-label="t('row.quantity')" :value="n" @input="onInput" @focus="($event.target as HTMLInputElement).select()"
          @keydown.enter="save" />
        <button type="button" class="step" :aria-label="t('row.more')" :disabled="n >= MAX_QUANTITY" @click="step(1)">+</button>
      </div>
      <p v-if="error" class="sheet-error" role="alert">{{ error }}</p>
      <div class="sheet-actions">
        <button type="button" class="btn ghost" @click="emit('close')">{{ t('walkin.cancel') }}</button>
        <button type="button" class="btn primary" :disabled="!ok" @click="save">{{ t('row.save') }}</button>
      </div>
    </section>
  </div>
</template>
