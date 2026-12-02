<script lang="ts">
  // Test-only parent: `unrelated` changes the parent's own state without touching `refreshKey`,
  // which is what happens in the real chat page on every streamed token.
  import RunTimeline from '../RunTimeline.svelte';
  let { refreshKey = 'k' }: { refreshKey?: string } = $props();
  let unrelated = $state(0);
</script>

<button type="button" onclick={() => (unrelated += 1)}>tick {unrelated}</button>
<RunTimeline conversationId="c1" {refreshKey} />
