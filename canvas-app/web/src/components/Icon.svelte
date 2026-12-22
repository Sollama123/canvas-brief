<script module>
  // 20 × 20 outlines, drawn for this app.
  const PATHS = {
    today: 'M4 5.5h12v10.5H4zM4 8.5h12M7 3.5v3M13 3.5v3M10 11v2.5',
    scheduled: 'M4 5.5h12v10.5H4zM4 8.5h12M7 3.5v3M13 3.5v3M7 11.5h.01M10 11.5h.01M13 11.5h.01M7 13.8h.01M10 13.8h.01',
    all: 'M4 5.5h.01M7.5 5.5H16M4 10h.01M7.5 10H16M4 14.5h.01M7.5 14.5H16',
    check: 'M4.5 10.5l3.7 3.7 7.3-8.4',
    plan: 'M10 5.2C8.4 4 6.3 3.8 4 4v11c2.3-.2 4.4 0 6 1.2 1.6-1.2 3.7-1.4 6-1.2V4c-2.3-.2-4.4 0-6 1.2zM10 5.2v11',
    progress: 'M10 3.5a6.5 6.5 0 106.5 6.5M10 7a3 3 0 103 3',
    settings: 'M3.5 6.5h7M14.5 6.5h2M3.5 13.5h2M9.5 13.5h7M12.5 4.5v4M7.5 11.5v4',
    search: 'M9 4a5 5 0 100 10A5 5 0 009 4zM12.8 12.8L16 16',
    list: 'M5 4h10v12H5zM8 8h4M8 11h4',
    repeat: 'M5 9V8a2 2 0 012-2h8M13 4l2 2-2 2M15 11v1a2 2 0 01-2 2H5M7 16l-2-2 2-2',
    back: 'M12.5 4.5L7 10l5.5 5.5',
  };
</script>

<script>
  let { name, size = 20 } = $props();
</script>

<svg width={size} height={size} viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.7"
     stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d={PATHS[name]} /></svg>
