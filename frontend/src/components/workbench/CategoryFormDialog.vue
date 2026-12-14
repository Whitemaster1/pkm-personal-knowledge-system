<script setup lang="ts">
import { computed, reactive, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import type { CategoryItem, CategoryTreeNode } from "@/api/categories";
import { extractApiError } from "@/api/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const props = defineProps<{
  visible: boolean;
  editingCategory: CategoryTreeNode | CategoryItem | null;
  defaultParentId?: number | null;
}>();

const emit = defineEmits<{
  "update:visible": [value: boolean];
  saved: [];
}>();

const taxonomyStore = useTaxonomyStore();

const form = reactive<{
  name: string;
  parent: number | null;
  order: number;
}>({
  name: "",
  parent: null,
  order: 0,
});

const submitting = ref(false);
const serverError = ref("");

const isEditing = computed(() => Boolean(props.editingCategory));
const dialogTitle = computed(() => (isEditing.value ? "编辑分类" : "新建分类"));

const selectableTree = computed(() =>
  taxonomyStore.getSelectableCategoryTree(props.editingCategory?.id ?? null),
);

watch(
  () => props.visible,
  (opened) => {
    if (!opened) return;
    serverError.value = "";
    if (props.editingCategory) {
      form.name = props.editingCategory.name;
      form.parent = props.editingCategory.parent;
      form.order = props.editingCategory.order;
    } else {
      form.name = "";
      form.parent = props.defaultParentId ?? null;
      form.order = 0;
    }
  },
);

async function handleSubmit() {
  const trimmedName = form.name.trim();
  if (!trimmedName) {
    serverError.value = "请输入分类名称";
    return;
  }
  if (trimmedName.length > 64) {
    serverError.value = "分类名称长度不能超过 64 个字符";
    return;
  }

  submitting.value = true;
  serverError.value = "";
  try {
    const payload = {
      name: trimmedName,
      parent: form.parent ?? null,
      order: form.order,
    };

    if (props.editingCategory) {
      await taxonomyStore.updateCategory(props.editingCategory.id, payload);
      ElMessage.success("分类已更新");
    } else {
      await taxonomyStore.createCategory(payload);
      ElMessage.success("分类已创建");
    }

    emit("update:visible", false);
    emit("saved");
  } catch (err: unknown) {
    const message = extractApiError(err, "保存分类失败");
    serverError.value = message;
    ElMessage.error(message);
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="dialogTitle"
    width="min(440px, calc(100vw - 24px))"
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

    <el-form label-position="top" class="category-form" @submit.prevent="handleSubmit">
      <el-form-item label="分类名称" required>
        <el-input
          v-model="form.name"
          maxlength="64"
          show-word-limit
          placeholder="请输入分类名称（1~64 字符）"
          autofocus
        />
      </el-form-item>

      <el-form-item label="父级分类">
        <el-tree-select
          v-model="form.parent"
          :data="selectableTree"
          node-key="id"
          :props="{ label: 'name', children: 'children', disabled: 'disabled' }"
          :check-strictly="true"
          :render-after-expand="false"
          clearable
          :value-on-clear="null"
          placeholder="无（作为根分类）"
          style="width: 100%"
        />
      </el-form-item>

      <el-form-item label="排序权重（数值越小越靠前）">
        <el-input-number v-model="form.order" :min="-999" :max="9999" />
      </el-form-item>
    </el-form>

    <template #footer>
      <div class="category-dialog-footer">
        <el-button @click="emit('update:visible', false)">取消</el-button>
        <el-button type="primary" :loading="submitting" @click="handleSubmit">
          {{ isEditing ? "保存修改" : "确认创建" }}
        </el-button>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.form-alert {
  margin-bottom: 14px;
}

.category-form :deep(.el-form-item__label) {
  color: var(--pkm-ink-primary);
}

.category-form :deep(.el-input__count),
.category-form :deep(.el-input-number input) {
  font-variant-numeric: tabular-nums;
}

.category-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 8px;
}

.category-dialog-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .category-form :deep(.el-input-number) {
    max-width: 100%;
  }

  .category-dialog-footer {
    justify-content: stretch;
  }

  .category-dialog-footer :deep(.el-button) {
    flex: 1 1 auto;
  }
}
</style>
