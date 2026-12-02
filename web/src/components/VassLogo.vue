<script setup>
// Logo oficial de Video Assistant (casa HA con "\//\" = VASS).
// Fuente de verdad: /branding/video-assistant-logo.psd — export PNG en
// web/public/logo.png (480×480, fondo transparente).
defineProps({
  size: { type: Number, default: 34 },
})
</script>

<template>
  <img src="/logo.png" :width="size" :height="size" alt="Video Assistant" />
</template>
