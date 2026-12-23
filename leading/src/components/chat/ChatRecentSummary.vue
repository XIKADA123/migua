<script setup>
defineProps({
  revealing: { type: Boolean, default: false },
  recent: { type: Object, default: null },
  live: { type: Object, default: null },
  offline: { type: Boolean, default: false },
  awaiting: { type: Boolean, default: false },
  counts: { type: Object, required: true },
  herLooksDelta: { type: Number, default: 0 },
});
</script>

<template>
  <div class="trace-summary" :class="{ 'is-revealed': revealing }">
    <div class="trace-recent">
      <span class="trace-side-k">我们最近在聊</span>
      <template v-if="!revealing && !recent">
        <span class="tl-skel-text" style="width: 62%"></span>
        <span class="tl-skel-text" style="width: 38%"></span>
      </template>
      <template v-else-if="recent || live">
        <p v-if="recent" class="trace-title">{{ recent.title }}</p>
        <p v-if="recent" class="trace-recent-when">{{ recent.range }}</p>
        <p v-if="recent && recent.said" class="trace-recent-said">{{ recent.said }}</p>
        <p v-if="live && live.text" class="trace-recent-reply">{{ live.text }}</p>
        <p v-else-if="live" class="trace-recent-wait">{{ live.state }}</p>
        <p v-else-if="recent && recent.reply" class="trace-recent-reply">{{ recent.reply }}</p>
        <p v-else-if="recent && recent.wait" class="trace-recent-wait">
          {{ awaiting ? "她还在回，话已经记下了。" : "这一句她还没回。" }}
        </p>
      </template>
      <p v-else-if="offline" class="trace-empty">她不在。</p>
      <p v-else class="trace-empty">还没有聊过什么。</p>
    </div>

    <aside class="trace-stats">
      <div class="trace-stat"><span>聊过</span><b>{{ revealing ? `${counts.topics} 个话题` : "—" }}</b></div>
      <div class="trace-stat"><span>留下</span><b>{{ revealing ? `${counts.retained} 段` : "—" }}</b></div>
      <div class="trace-stat"><span>已过去</span><b>{{ revealing ? `${counts.faded} 段` : "—" }}</b></div>
      <div class="trace-stat"><span>她回看</span><b>{{ revealing ? `${counts.herLooks} 次` : "—" }}<i v-if="revealing && herLooksDelta > 0" class="trace-stat-delta">+{{ herLooksDelta }}</i></b></div>
      <div class="trace-stat"><span>你回看</span><b>{{ revealing ? `${counts.yourLooks} 次` : "—" }}</b></div>
    </aside>
  </div>
</template>
