<script setup lang="ts">
import { Link, Refresh } from "@element-plus/icons-vue";
import { useAppStore } from "@/stores/app";

defineProps<{
  visible: boolean;
}>();

defineEmits<{
  "update:visible": [value: boolean];
}>();

const appStore = useAppStore();
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="系统运行状态（/api/health/）"
    width="min(560px, calc(100vw - 24px))"
    @update:model-value="$emit('update:visible', $event)"
  >
    <el-alert
      v-if="appStore.healthError"
      :title="appStore.healthError"
      type="warning"
      show-icon
      :closable="false"
    />

    <el-skeleton v-else-if="!appStore.health" :rows="3" animated />

    <div v-else class="status-grid">
      <div class="metric-card">
        <span class="metric-label">服务状态</span>
        <el-tag
          :type="appStore.health.status === 'ok' ? 'success' : 'warning'"
          class="metric-tag-mono"
        >
          {{ appStore.health.status }} (v{{ appStore.health.version }})
        </el-tag>
      </div>

      <div class="metric-card">
        <span class="metric-label">数据库引擎</span>
        <el-tag type="info" class="metric-tag-mono">{{ appStore.health.database }}</el-tag>
      </div>

      <div class="metric-card">
        <span class="metric-label">云端 AI 接口</span>
        <el-tag :type="appStore.health.ai_configured ? 'success' : 'info'">
          {{ appStore.health.ai_configured ? "已配置" : "未配置（已优雅降级）" }}
        </el-tag>
      </div>

      <div class="metric-card">
        <span class="metric-label">本地 OCR 引擎</span>
        <el-tag :type="appStore.health.ocr_available ? 'success' : 'info'">
          {{ appStore.health.ocr_available ? "就绪" : "待 M8 安装" }}
        </el-tag>
      </div>
    </div>

    <template #footer>
      <div class="dialog-footer">
        <el-button
          :icon="Refresh"
          :loading="appStore.healthLoading"
          @click="appStore.loadHealth"
        >
          刷新检测
        </el-button>
        <el-button
          type="primary"
          plain
          tag="a"
          href="/api/docs/"
          target="_blank"
          rel="noopener noreferrer"
          :icon="Link"
        >
          Swagger 文档
        </el-button>
        <el-button @click="$emit('update:visible', false)">关闭</el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.status-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 12px;
}

.metric-card {
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 8px;
  padding: 12px 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
}

.metric-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.metric-tag-mono {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  max-width: 100%;
  height: auto;
  white-space: normal;
  word-break: break-all;
  line-height: 1.4;
  padding-top: 3px;
  padding-bottom: 3px;
}

.metric-tag-mono :deep(.el-tag__content) {
  max-width: 100%;
  white-space: normal;
  word-break: break-all;
  line-height: 1.4;
}

.dialog-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.dialog-footer a.el-button {
  text-decoration: none;
}

.dialog-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .status-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 10px;
  }

  .dialog-footer {
    justify-content: stretch;
  }

  .dialog-footer :deep(.el-button) {
    flex: 1 1 auto;
  }
}
</style>
