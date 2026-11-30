<script setup lang="ts">
import { rowResultText, type RowResult } from '../lib/rowCommands'
import { formatTime } from '../lib/date'
import { t } from '../i18n'

// spec v4 §7.4: the outcome of row commands, styled like the v3 result bar.
defineProps<{ results: RowResult[] }>()
const emit = defineEmits<{ dismiss: [id: string]; show: [orderId: string] }>()
const icon = { sending: '', done: '✓', failed: '⚠' } as const
const canShow = (r: RowResult) => r.state === 'done' && r.op !== 'delete'
</script>
<template>
  <div v-if="results.length" class="results" role="status">
    <div v-for="r in results" :key="r.id" class="res" :class="r.state">
      <span v-if="icon[r.state]" class="icon" aria-hidden="true">{{ icon[r.state] }}</span>
      <span v-else class="spin" aria-hidden="true" />
      <component :is="canShow(r) ? 'button' : 'span'" class="body" :type="canShow(r) ? 'button' : undefined"
        @click="canShow(r) && emit('show', r.orderId)">
        <span class="title">{{ rowResultText(r, t).title }}</span>
        <small>{{ [rowResultText(r, t).detail, formatTime(r.at)].filter(Boolean).join(' · ') }}</small>
      </component>
      <button v-if="r.state === 'failed'" type="button" class="act" :aria-label="t('voice.close')"
        @click="emit('dismiss', r.id)">✕</button>
    </div>
  </div>
</template>
