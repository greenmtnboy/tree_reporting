<template>
  <!-- Holds the chat's column while its chunk loads, so the page is laid out
       at its final width from first paint instead of shifting left when the
       panel arrives. Same box and header as ChatPanel.vue's. -->
  <aside class="chat-panel-placeholder" aria-hidden="true">
    <div class="chat-panel-placeholder__header">Assistant</div>
  </aside>
</template>

<style scoped>
.chat-panel-placeholder {
  width: 360px;
  min-width: 360px;
  height: 100%;
  background: linear-gradient(180deg, rgba(var(--surface-raised-rgb), 0.54), rgba(var(--surface-rgb), 0.62));
  border-left: 1px solid rgba(var(--accent-rgb), 0.1);
  z-index: 15;
}

.chat-panel-placeholder__header {
  display: flex;
  align-items: center;
  min-height: 64px;
  padding: 12px 20px;
  border-bottom: 1px solid var(--color-border);
  font-family: var(--font-display);
  font-weight: 400;
  color: var(--color-ink);
  font-size: 1.2rem;
}
</style>
