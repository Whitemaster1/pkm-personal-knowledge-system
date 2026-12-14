<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import { Folder, RefreshRight, Search, StarFilled } from "@element-plus/icons-vue";
import { extractApiError, formatDateTime } from "@/api/notes";
import {
  parseHighlightSegments,
  searchNotesApi,
  type SearchQueryParams,
  type SearchResultItem,
} from "@/api/search";
import WorkbenchPageShell from "@/components/workbench/WorkbenchPageShell.vue";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

type CategoryFilterValue = number | "unclassified" | null;

interface CategoryFilterOption {
  id: number | "unclassified";
  name: string;
  children: CategoryFilterOption[];
}

const router = useRouter();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const queryInput = ref("");
const selectedCategory = ref<CategoryFilterValue>(null);
const includeChildren = ref(false);
const selectedTag = ref<number | null>(null);
const favoriteOnly = ref(false);

const page = ref(1);
const pageSize = ref(20);
const total = ref(0);
const results = ref<SearchResultItem[]>([]);
const loading = ref(false);
const hasSearched = ref(false);
const errorMessage = ref<string | null>(null);

let searchSeq = 0;
let debounceTimer: ReturnType<typeof setTimeout> | null = null;

const categoryFilterOptions = computed<CategoryFilterOption[]>(() => {
  const mapNodes = (
    nodes: typeof taxonomyStore.categoryTree,
  ): CategoryFilterOption[] =>
    nodes.map((node) => ({
      id: node.id,
      name: node.name,
      children: mapNodes(node.children),
    }));

  return [
    { id: "unclassified", name: "未分类", children: [] },
    ...mapNodes(taxonomyStore.categoryTree),
  ];
});

const isNumericCategory = computed(() => typeof selectedCategory.value === "number");

const hasAnyCondition = computed(
  () =>
    queryInput.value.trim().length > 0 ||
    selectedCategory.value !== null ||
    selectedTag.value !== null ||
    favoriteOnly.value,
);

function clearDebounceTimer() {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
}

function buildSearchParams(): SearchQueryParams {
  const params: SearchQueryParams = {
    page: page.value,
    page_size: pageSize.value,
  };
  const q = queryInput.value.trim();
  if (q) {
    params.q = q;
  }
  if (selectedCategory.value !== null) {
    params.category = selectedCategory.value;
    if (typeof selectedCategory.value === "number") {
      params.include_children = includeChildren.value;
    }
  }
  if (selectedTag.value !== null) {
    params.tag = selectedTag.value;
  }
  if (favoriteOnly.value) {
    params.is_favorite = true;
  }
  return params;
}

function resetToGuideState() {
  clearDebounceTimer();
  searchSeq += 1;
  loading.value = false;
  hasSearched.value = false;
  errorMessage.value = null;
  results.value = [];
  total.value = 0;
}

async function executeSearch() {
  if (!hasAnyCondition.value) {
    resetToGuideState();
    return;
  }

  const seq = ++searchSeq;
  loading.value = true;
  errorMessage.value = null;

  try {
    const res = await searchNotesApi(buildSearchParams());
    if (seq !== searchSeq) return;
    results.value = res.results;
    total.value = res.count;
    hasSearched.value = true;
  } catch (err: unknown) {
    if (seq !== searchSeq) return;
    errorMessage.value = extractApiError(err, "搜索笔记失败，请稍后重试");
    results.value = [];
    total.value = 0;
    hasSearched.value = true;
  } finally {
    if (seq === searchSeq) {
      loading.value = false;
    }
  }
}

function scheduleSearch(resetPage = true) {
  clearDebounceTimer();
  if (resetPage) {
    page.value = 1;
  }
  if (!hasAnyCondition.value) {
    resetToGuideState();
    return;
  }
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    void executeSearch();
  }, 300);
}

function handleImmediateSearch() {
  clearDebounceTimer();
  page.value = 1;
  void executeSearch();
}

function handleClearAll() {
  clearDebounceTimer();
  queryInput.value = "";
  selectedCategory.value = null;
  includeChildren.value = false;
  selectedTag.value = null;
  favoriteOnly.value = false;
  page.value = 1;
  resetToGuideState();
}

function handleQueryClear() {
  queryInput.value = "";
  clearDebounceTimer();
  page.value = 1;
  if (hasAnyCondition.value) {
    void executeSearch();
  } else {
    resetToGuideState();
  }
}

watch(queryInput, (nextVal, prevVal) => {
  if (nextVal === prevVal) return;
  scheduleSearch(true);
});

watch(
  [selectedCategory, includeChildren, selectedTag, favoriteOnly],
  ([nextCategory], [prevCategory]) => {
    if (nextCategory !== prevCategory && typeof nextCategory !== "number" && includeChildren.value) {
      includeChildren.value = false;
      return;
    }
    clearDebounceTimer();
    page.value = 1;
    if (hasAnyCondition.value) {
      void executeSearch();
    } else {
      resetToGuideState();
    }
  },
);

function handlePageChange(nextPage: number) {
  page.value = Math.max(1, nextPage);
  void executeSearch();
}

function handlePageSizeChange(nextSize: number) {
  pageSize.value = nextSize;
  page.value = 1;
  void executeSearch();
}

async function handleOpenNote(noteId: number) {
  const ok = await notesStore.selectNote(noteId);
  if (!ok) return;
  notesStore.mobileTab = "editor";
  await router.push("/");
}

function getTitleSegments(item: SearchResultItem) {
  const raw = item.title_highlighted || item.title || "无标题笔记";
  return parseHighlightSegments(raw);
}

function getSnippetSegments(item: SearchResultItem) {
  return parseHighlightSegments(item.snippet || "");
}

onUnmounted(() => {
  clearDebounceTimer();
  searchSeq += 1;
});
</script>

<template>
  <WorkbenchPageShell page-title="全文搜索">
    <template #topbar-actions>
      <span v-if="hasSearched && !errorMessage" class="search-count-pill">
        共 {{ total }} 条结果
      </span>
      <span v-else class="search-count-pill is-muted">关键词高亮检索</span>
    </template>

    <template #default="{ isMobile }">
      <div class="search-page-container">
        <!-- 搜索输入与筛选控制面板 -->
        <section class="search-controls-card" aria-label="搜索条件">
          <div class="search-input-row">
            <el-input
              v-model="queryInput"
              size="large"
              clearable
              placeholder="输入关键词搜索笔记标题与正文（支持空格多词匹配）..."
              class="search-keyword-input"
              @keyup.enter="handleImmediateSearch"
              @clear="handleQueryClear"
            >
              <template #prefix>
                <el-icon><Search /></el-icon>
              </template>
            </el-input>

            <el-button
              type="primary"
              size="large"
              :icon="Search"
              :loading="loading"
              class="search-submit-btn"
              @click="handleImmediateSearch"
            >
              搜索
            </el-button>
          </div>

          <div class="search-filters-row">
            <div class="filter-control">
              <span class="filter-label">分类</span>
              <el-tree-select
                v-model="selectedCategory"
                :data="categoryFilterOptions"
                node-key="id"
                :props="{ label: 'name', children: 'children' }"
                :check-strictly="true"
                :render-after-expand="false"
                clearable
                :value-on-clear="null"
                placeholder="全部分类"
                class="filter-select category-filter"
              />
            </div>

            <div v-if="isNumericCategory" class="filter-control filter-switch-wrap">
              <el-switch
                v-model="includeChildren"
                size="small"
                active-text="含子分类"
              />
            </div>

            <div class="filter-control">
              <span class="filter-label">标签</span>
              <el-select
                v-model="selectedTag"
                clearable
                filterable
                :value-on-clear="null"
                placeholder="全部标签"
                class="filter-select tag-filter"
              >
                <el-option
                  v-for="tag in taxonomyStore.tags"
                  :key="tag.id"
                  :label="tag.name"
                  :value="tag.id"
                >
                  <span class="tag-option-row">
                    <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                    <span>{{ tag.name }}</span>
                  </span>
                </el-option>
              </el-select>
            </div>

            <div class="filter-control filter-switch-wrap">
              <el-switch
                v-model="favoriteOnly"
                size="small"
                active-text="仅看收藏"
              />
            </div>

            <el-button
              v-if="hasAnyCondition"
              link
              type="primary"
              size="small"
              :icon="RefreshRight"
              class="filter-reset-btn"
              @click="handleClearAll"
            >
              清空重置
            </el-button>
          </div>
        </section>

        <!-- 搜索结果独立滚动容器（overscroll-behavior: contain） -->
        <div class="search-results-scroll">
          <div v-if="loading && results.length === 0" class="search-state-box">
            <el-skeleton :rows="6" animated />
          </div>

          <div v-else-if="errorMessage" class="search-empty-card is-error">
            <p class="empty-title">检索未能完成</p>
            <p class="empty-desc">{{ errorMessage }}</p>
            <el-button type="primary" plain @click="executeSearch">重新搜索</el-button>
          </div>

          <div v-else-if="!hasAnyCondition && !hasSearched" class="search-empty-card">
            <el-icon class="guide-icon"><Search /></el-icon>
            <p class="empty-title">在你的知识库中检索</p>
            <p class="empty-desc">
              输入关键词即可实时检索标题与正文，标题匹配优先排序；也可单独通过上方分类、标签或收藏筛选。
            </p>
            <div class="guide-actions">
              <el-button plain size="small" @click="favoriteOnly = true">
                只看我的收藏
              </el-button>
              <el-button plain size="small" @click="selectedCategory = 'unclassified'">
                筛选未分类笔记
              </el-button>
            </div>
          </div>

          <div v-else-if="hasSearched && results.length === 0" class="search-empty-card">
            <p class="empty-title">未找到匹配的笔记</p>
            <p class="empty-desc">
              请尝试更换关键词，或放宽分类、标签与收藏筛选条件。
            </p>
            <el-button type="primary" plain size="small" @click="handleClearAll">
              清空筛选条件
            </el-button>
          </div>

          <div v-else class="search-result-list">
            <button
              v-for="item in results"
              :key="item.id"
              type="button"
              class="search-result-card"
              @click="handleOpenNote(item.id)"
            >
              <div class="result-card-header">
                <h2 class="result-title">
                  <template v-for="(seg, idx) in getTitleSegments(item)" :key="idx">
                    <mark v-if="seg.highlighted" class="search-mark">{{ seg.text }}</mark>
                    <template v-else>{{ seg.text }}</template>
                  </template>
                </h2>

                <div class="result-header-badges">
                  <el-icon v-if="item.is_favorite" class="result-fav-icon" title="已收藏">
                    <StarFilled />
                  </el-icon>
                  <span v-if="item.match_count > 0" class="match-count-badge">
                    命中 {{ item.match_count }} 处
                  </span>
                </div>
              </div>

              <p v-if="item.snippet" class="result-snippet">
                <template v-for="(seg, idx) in getSnippetSegments(item)" :key="idx">
                  <mark v-if="seg.highlighted" class="search-mark">{{ seg.text }}</mark>
                  <template v-else>{{ seg.text }}</template>
                </template>
              </p>

              <div class="result-meta-row">
                <span class="meta-chip is-category">
                  <el-icon><Folder /></el-icon>
                  <span>{{ item.category_detail?.name || "未分类" }}</span>
                </span>

                <span
                  v-for="tag in item.tags_detail"
                  :key="tag.id"
                  class="meta-chip is-tag"
                >
                  <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                  <span>{{ tag.name }}</span>
                </span>

                <span class="result-updated-time">
                  更新于 {{ formatDateTime(item.updated_at) }}
                </span>
              </div>
            </button>
          </div>
        </div>

        <!-- 分页栏 -->
        <div v-if="total > 0" class="search-pagination-bar">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            :total="total"
            :pager-count="isMobile ? 5 : 7"
            :layout="isMobile ? 'prev, pager, next' : 'total, sizes, prev, pager, next'"
            @current-change="handlePageChange"
            @size-change="handlePageSizeChange"
          />
        </div>
      </div>
    </template>
  </WorkbenchPageShell>
</template>

<style scoped>
.search-count-pill {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.search-count-pill.is-muted {
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
}

.search-page-container {
  width: 100%;
  max-width: 940px;
  margin: 0 auto;
  padding: 20px 28px 14px;
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
  overflow: hidden;
}

.search-controls-card {
  flex-shrink: 0;
  min-width: 0;
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.search-input-row {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}

.search-keyword-input {
  flex: 1;
  min-width: 0;
}

.search-keyword-input :deep(.el-input__wrapper) {
  border-radius: var(--pkm-radius-md);
}

.search-submit-btn {
  flex-shrink: 0;
}

.search-filters-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
  min-width: 0;
}

.filter-control {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.filter-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.filter-select {
  width: 170px;
}

.filter-select :deep(.el-select__wrapper) {
  border-radius: var(--pkm-radius-md);
}

.tag-option-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tag-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.filter-reset-btn {
  margin-left: auto;
}

.search-results-scroll {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 2px 2px 12px;
}

.search-state-box {
  padding: 16px 8px;
}

.search-empty-card {
  margin: 24px auto 0;
  max-width: 460px;
  padding: 32px 24px;
  border-radius: var(--pkm-radius-xl);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.search-empty-card.is-error {
  border-color: rgba(184, 59, 59, 0.24);
}

.guide-icon {
  font-size: 28px;
  color: var(--pkm-ink-muted);
}

.empty-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 17px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.empty-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--pkm-ink-secondary);
}

.guide-actions {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.guide-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.search-result-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.search-result-card {
  width: 100%;
  min-width: 0;
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  border-radius: var(--pkm-radius-lg);
  padding: 14px 16px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  text-align: left;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.search-result-card:hover {
  border-color: var(--pkm-accent-border);
  background-color: var(--pkm-bg-list);
  box-shadow: none;
}

.result-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
  min-width: 0;
}

.result-title {
  margin: 0;
  flex: 1;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--pkm-ink-primary);
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.result-header-badges {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.result-fav-icon {
  font-size: 15px;
  color: var(--pkm-amber);
}

.match-count-badge {
  padding: 2px 8px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-accent);
}

.result-snippet {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--pkm-ink-secondary);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.search-mark {
  padding: 0 2px;
  border-radius: var(--pkm-radius-sm);
  background-color: rgba(180, 105, 30, 0.18);
  color: var(--pkm-ink-primary);
  font-weight: 600;
}

.result-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  padding-top: 2px;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  font-size: 11px;
  color: var(--pkm-ink-secondary);
}

.result-updated-time {
  margin-left: auto;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.search-pagination-bar {
  flex-shrink: 0;
  display: flex;
  justify-content: center;
  max-width: 100%;
  overflow-x: auto;
  padding-top: 6px;
  border-top: 1px solid var(--pkm-border);
}

@media (max-width: 899px) {
  .search-count-pill.is-muted {
    display: none;
  }

  .search-page-container {
    padding: 12px 12px 10px;
    gap: 10px;
  }

  .search-controls-card {
    padding: 12px;
    gap: 10px;
  }

  .search-input-row {
    gap: 8px;
  }

  .filter-control:not(.filter-switch-wrap) {
    flex: 1 1 140px;
    max-width: 100%;
  }

  .filter-select {
    width: 100%;
    flex: 1;
    min-width: 0;
  }

  .result-updated-time {
    margin-left: 0;
    width: 100%;
  }
}
</style>
