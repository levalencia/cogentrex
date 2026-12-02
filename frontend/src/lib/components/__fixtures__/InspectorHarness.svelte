<script lang="ts">
  // Test-only parent that behaves like Workbench: it owns the streaming message in state and
  // changes its text on every "token" and its status when the run ends.
  import Inspector from '../Inspector.svelte';
  import type { Message } from '$lib/types';
  const stats = { iterations: 0, tools: 0, latency: '-', tokens: '-' };
  let message = $state<Message>({ id: 1, role: 'assistant', content: '', timestamp: '10:00', status: 'streaming' } as Message);
</script>

<button type="button" onclick={() => (message.content += 'x')}>token</button>
<button type="button" onclick={() => { message.status = 'completed'; message.run_id = 'r1'; }}>finish</button>
<Inspector {stats} conversationId="c1" {message} active="run" />
