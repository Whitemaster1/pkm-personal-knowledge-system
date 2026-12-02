<script setup lang="ts">
import { nextTick, ref, watch } from "vue";
import { Document, Loading } from "@element-plus/icons-vue";
import type { NoteTitleItem } from "@/api/notes";

const props = defineProps<{
  visible: boolean;
  top: number;
  left: number;
  width: number;
  query: string;
  loading: boolean;
  items: NoteTitleItem[];
  activeIndex: number;
}>();

const emit = defineEmits<{
  select: [item: NoteTitleItem];
  hover: [index: number];
}>();

const listRef = ref<HTMLElement | null>(null);

watch(
  () => [props.visible, props.activeIndex, props.items.length] as const,
  async ([visible, index]) => {
    if (!visible || index < 0) return;
    await nextTick();
    const container = listRef.value;
    if (!container) return;
    const activeBtn = container.querySelector<HTMLElement>(`[data-suggest-index="${index}"]`);
    activeBtn?.scrollIntoView({ block: "nearest" });
  },
);
</script>

<template>
  <Teleport to="body">
    <div
      v-if="visible"
      class="wiki-suggest-popover"
      role="listbox"
      aria-label="双链笔记标题联想"
      :style="{
        top: `${top}px`,
        left: `${left}px`,
        width: `${width}px`,
      }"
      @mousedown.prevent
    >
      <div class="wiki-suggest-header">
        <span class="wiki-suggest-label">引用笔记</span>
        <span v-if="query" class="wiki-suggest-query" :title="query">
          「{{ query }}」
        </span>
      </div>

      <div ref="listRef" class="wiki-suggest-list">
        <div v-if="loading && items.length === 0" class="wiki-suggest-state">
          <el-icon class="is-loading"><Loading /></el-icon>
          <span>正在检索笔记标题...</span>
        </div>

        <div v-else-if="items.length === 0" class="wiki-suggest-state is-empty">
          <span>未找到匹配的已有笔记，可继续输入并闭合 ]] 稍后一键创建</span>
        </div>

        <button
          v-for="(item, index) in items"
          v-else
          :key="item.id"
          type="button"
          role="option"
          :aria-selected="index === activeIndex"
          :data-suggest-index="index"
          class="wiki-suggest-item"
          :class="{ 'is-active': index === activeIndex }"
          @mousedown.prevent="emit('select', item)"
          @mouseenter="emit('hover', index)"
        >
          <el-icon class="wiki-suggest-item-icon"><Document /></el-icon>
          <span class="wiki-suggest-item-title" :title="item.title || '无标题笔记'">
            {{ item.title || "无标题笔记" }}
          </span>
        </button>
      </div>

      <div class="wiki-suggest-footer">
        <span>↑↓ 切换</span>
        <span>Enter / Tab 插入</span>
        <span>Esc 关闭</span>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.wiki-suggest-popover {
  position: fixed;
  z-index: 20500;
  border-radius: 12px;
  background-color: #ffffff;
  border: 1px solid rgba(55, 53, 47, 0.12);
  box-shadow:
    0 10px 30px rgba(15, 23, 42, 0.12),
    0 2px 8px rgba(15, 23, 42, 0.06);
  overflow: hidden;
  display: flex;
  flex-direction: column;
  color: #37352f;
}

.wiki-suggest-header {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 10px 6px;
  border-bottom: 1px solid rgba(55, 53, 47, 0.06);
  background-color: #fafaf9;
  font-size: 11px;
  color: #8f8e88;
}

.wiki-suggest-label {
  font-weight: 600;
  flex-shrink: 0;
}

.wiki-suggest-query {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #5f5e58;
}

.wiki-suggest-list {
  max-height: 184px;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 4px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.wiki-suggest-state {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 10px 10px;
  font-size: 12px;
  color: #8f8e88;
  line-height: 1.45;
}

.wiki-suggest-item {
  width: 100%;
  border: none;
  background: transparent;
  border-radius: 8px;
  padding: 7px 9px;
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: #37352f;
  cursor: pointer;
  text-align: left;
}

.wiki-suggest-item:hover,
.wiki-suggest-item.is-active {
  background-color: rgba(37, 99, 235, 0.08);
  color: #1d4ed8;
}

.wiki-suggest-item-icon {
  font-size: 14px;
  color: #8f8e88;
  flex-shrink: 0;
}

.wiki-suggest-item.is-active .wiki-suggest-item-icon {
  color: #2563eb;
}

.wiki-suggest-item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wiki-suggest-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 5px 10px;
  border-top: 1px solid rgba(55, 53, 47, 0.06);
  background-color: #fafaf9;
  font-size: 11px;
  color: #9b9a97;
}
</style>
