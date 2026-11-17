<script setup>
// Logo: casa de Home Assistant con "\//\" dentro — las diagonales forman
// "VA" (V = \/, A = /\ sin travesaño), igual que MA usa "III/\" para "MA".
defineProps({
  size: { type: Number, default: 34 },
})
</script>

<template>
  <svg :width="size" :height="size" viewBox="0 0 48 48" fill="none"
       role="img" aria-label="Video Assistant">
    <rect width="48" height="48" rx="11" fill="#1E9AEF" />
    <path d="M24 7.5 L41.5 22.5 H37.5 V40 H10.5 V22.5 H6.5 Z"
          stroke="white" stroke-width="2.6" stroke-linejoin="round" fill="none" />
    <path d="M16.5 24 L20.5 33.5 M24.5 24 L20.5 33.5 M26.5 33.5 L30.5 24 M30.5 24 L34.5 33.5"
          stroke="white" stroke-width="2.6" stroke-linecap="round" />
  </svg>
</template>
