<script setup lang="ts">
import { reactive, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import { Delete, Edit, Plus } from "@element-plus/icons-vue";
import { extractApiError } from "@/api/notes";
import { TAG_COLOR_REGEX, TAG_PRESET_COLORS, type TagItem } from "@/api/tags";
import { useTaxonomyStore } from "@/stores/taxonomy";

const props = defineProps<{
  visible: boolean;
}>();

const emit = defineEmits<{
  "update:visible": [value: boolean];
  changed: [deletedTagId?: number];
}>();

const taxonomyStore = useTaxonomyStore();

const editingTagId = ref<number | null>(null);
const submitting = ref(false);
const serverError = ref("");

const form = reactive({
  name: "",
  color: (TAG_PRESET_COLORS[0] ?? "#1E5A6E") as string,
});

function resetForm() {
  editingTagId.value = null;
  form.name = "";
  form.color = TAG_PRESET_COLORS[0] ?? "#1E5A6E";
  serverError.value = "";
}

watch(
  () => props.visible,
  (opened) => {
    if (opened) {
      resetForm();
    }
  },
);

function startEdit(tag: TagItem) {
  editingTagId.value = tag.id;
  form.name = tag.name;
  form.color = tag.color;
  serverError.value = "";
}

async function handleSubmit() {
  const trimmedName = form.name.trim();
  const normalizedColor = form.color.trim().toUpperCase();

  if (!trimmedName) {
    serverError.value = "请输入标签名称";
    return;
  }
  if (trimmedName.length > 50) {
    serverError.value = "标签名称长度不能超过 50 个字符";
    return;
  }
  if (!TAG_COLOR_REGEX.test(normalizedColor)) {
    serverError.value = "请输入有效的 #RRGGBB 十六进制色值（如 #1E5A6E）";
    return;
  }

  submitting.value = true;
  serverError.value = "";
  try {
    if (editingTagId.value !== null) {
      await taxonomyStore.updateTag(editingTagId.value, {
        name: trimmedName,
        color: normalizedColor,
      });
      ElMessage.success("标签已更新");
    } else {
      await taxonomyStore.createTag({
        name: trimmedName,
        color: normalizedColor,
      });
      ElMessage.success("标签已创建");
    }

    resetForm();
    emit("changed");
  } catch (err: unknown) {
    const message = extractApiError(err, "保存标签失败");
    serverError.value = message;
    ElMessage.error(message);
  } finally {
    submitting.value = false;
  }
}

async function handleDelete(tag: TagItem) {
  try {
    await ElMessageBox.confirm(
      `确定删除标签「${tag.name}」吗？仅会从关联笔记中解绑，不会删除任何笔记。`,
      "删除标签",
      {
        type: "warning",
        confirmButtonText: "确认删除",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  try {
    await taxonomyStore.deleteTag(tag.id);
    if (editingTagId.value === tag.id) {
      resetForm();
    }
    ElMessage.success("标签已删除");
    emit("changed", tag.id);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "删除标签失败"));
  }
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="标签管理"
    width="min(560px, calc(100vw - 24px))"
    @update:model-value="emit('update:visible', $event)"
  >
    <el-alert
      v-if="serverError"
      :title="serverError"
      type="error"
      show-icon
      :closable="false"
      class="form-alert"
    />

    <div class="tag-form-box">
      <div class="form-mode-title">
        {{ editingTagId !== null ? "编辑标签" : "新建标签" }}
      </div>

      <div class="form-row">
        <el-input
          v-model="form.name"
          maxlength="50"
          placeholder="标签名称（1~50 字符）"
          class="name-input"
          @keyup.enter="handleSubmit"
        />

        <el-input
          v-model="form.color"
          maxlength="7"
          placeholder="#1E5A6E"
          class="color-input"
          @keyup.enter="handleSubmit"
        >
          <template #prefix>
            <span
              class="color-preview"
              :style="{
                backgroundColor: TAG_COLOR_REGEX.test(form.color.trim())
                  ? form.color.trim()
                  : 'var(--pkm-ink-muted)',
              }"
            />
          </template>
        </el-input>

        <el-button
          type="primary"
          :icon="editingTagId !== null ? Edit : Plus"
          :loading="submitting"
          @click="handleSubmit"
        >
          {{ editingTagId !== null ? "保存" : "添加" }}
        </el-button>

        <el-button v-if="editingTagId !== null" @click="resetForm">
          取消编辑
        </el-button>
      </div>

      <div class="palette-row">
        <span class="palette-label">预设色板：</span>
        <button
          v-for="color in TAG_PRESET_COLORS"
          :key="color"
          type="button"
          class="palette-swatch"
          :class="{ 'is-selected': form.color.toUpperCase() === color }"
          :style="{ backgroundColor: color }"
          :title="color"
          @click="form.color = color"
        />
      </div>
    </div>

    <div class="tag-list-wrap">
      <el-empty
        v-if="taxonomyStore.tags.length === 0"
        description="暂无标签，可在上方新建"
        :image-size="60"
      />

      <div v-else class="tag-manage-list">
        <div v-for="tag in taxonomyStore.tags" :key="tag.id" class="tag-manage-item">
          <div class="tag-info">
            <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
            <span class="tag-name">{{ tag.name }}</span>
            <span class="tag-color-code">{{ tag.color }}</span>
            <el-tag size="small" type="info" class="tag-count-pill">{{ tag.note_count }} 篇笔记</el-tag>
          </div>

          <div class="tag-actions">
            <el-button link type="primary" :icon="Edit" @click="startEdit(tag)">
              编辑
            </el-button>
            <el-button link type="danger" :icon="Delete" @click="handleDelete(tag)">
              删除
            </el-button>
          </div>
        </div>
      </div>
    </div>

    <template #footer>
      <el-button @click="emit('update:visible', false)">完成</el-button>
    </template>
  </el-dialog>
</template>

<style scoped>
.form-alert {
  margin-bottom: 12px;
}

.tag-form-box {
  padding: 12px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  margin-bottom: 16px;
}

.form-mode-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  margin-bottom: 10px;
}

.form-row {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.form-row :deep(.el-button + .el-button) {
  margin-left: 0;
}

.name-input {
  flex: 1 1 180px;
}

.color-input {
  width: 120px;
}

.color-input :deep(.el-input__inner) {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
}

.color-preview {
  display: inline-block;
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 1px solid var(--pkm-border-strong);
}

.palette-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 10px;
}

.palette-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.palette-swatch {
  width: 22px;
  height: 22px;
  border-radius: 50%;
  border: 2px solid var(--pkm-bg-elevated);
  box-shadow: 0 0 0 1px var(--pkm-border-strong);
  cursor: pointer;
  transition: box-shadow 0.16s ease, border-color 0.16s ease;
}

.palette-swatch:hover {
  box-shadow: 0 0 0 2px var(--pkm-accent-border);
}

.palette-swatch.is-selected {
  box-shadow: 0 0 0 2px var(--pkm-accent);
}

.tag-list-wrap {
  max-height: 300px;
  overflow-y: auto;
  overscroll-behavior: contain;
}

.tag-manage-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.tag-manage-item {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 12px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
}

.tag-info {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.tag-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  flex-shrink: 0;
}

.tag-name {
  font-size: 14px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.tag-color-code {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
}

.tag-count-pill {
  font-variant-numeric: tabular-nums;
}

.tag-actions {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

@media (max-width: 899px) {
  .name-input {
    flex: 1 1 100%;
  }

  .color-input {
    flex: 1 1 120px;
    width: auto;
    min-width: 0;
  }

  .tag-manage-item {
    flex-wrap: wrap;
  }
}
</style>
