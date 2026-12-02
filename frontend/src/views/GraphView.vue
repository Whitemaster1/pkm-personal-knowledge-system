<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import * as echarts from "echarts/core";
import { GraphChart, type GraphSeriesOption } from "echarts/charts";
import {
  LegendComponent,
  TooltipComponent,
  type LegendComponentOption,
  type TooltipComponentOption,
} from "echarts/components";
import type { ComposeOption, ECElementEvent, EChartsType } from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { Aim, Refresh, Share } from "@element-plus/icons-vue";
import {
  fetchGraphApi,
  type GraphLinkItem,
  type GraphNodeItem,
  type GraphQueryParams,
} from "@/api/graph";
import { extractApiError, formatDateTime } from "@/api/notes";
import WorkbenchPageShell from "@/components/workbench/WorkbenchPageShell.vue";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

echarts.use([GraphChart, TooltipComponent, LegendComponent, CanvasRenderer]);

type GraphOption = ComposeOption<
  GraphSeriesOption | TooltipComponentOption | LegendComponentOption
>;

type CategoryFilterValue = number | "unclassified" | null;

interface CategoryFilterOption {
  id: number | "unclassified";
  name: string;
  children: CategoryFilterOption[];
}

const CATEGORY_PALETTE = [
  "#2563eb",
  "#059669",
  "#d97706",
  "#7c3aed",
  "#db2777",
  "#0891b2",
  "#ea580c",
  "#4f46e5",
];
const UNCLASSIFIED_COLOR = "#9ca3af";

const router = useRouter();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const selectedCategory = ref<CategoryFilterValue>(null);
const includeIsolated = ref(true);

const loading = ref(false);
const errorMessage = ref<string | null>(null);
const nodes = ref<GraphNodeItem[]>([]);
const links = ref<GraphLinkItem[]>([]);

const chartContainerRef = ref<HTMLElement | null>(null);
let chartInstance: EChartsType | null = null;
let resizeObserver: ResizeObserver | null = null;
let graphSeq = 0;
const nodeMetaMap = new Map<string, GraphNodeItem>();

const categoryFilterOptions = computed<CategoryFilterOption[]>(() => {
  const mapNodes = (
    items: typeof taxonomyStore.categoryTree,
  ): CategoryFilterOption[] =>
    items.map((item) => ({
      id: item.id,
      name: item.name,
      children: mapNodes(item.children),
    }));

  return [
    { id: "unclassified", name: "未分类", children: [] },
    ...mapNodes(taxonomyStore.categoryTree),
  ];
});

const hasFilter = computed(
  () => selectedCategory.value !== null || !includeIsolated.value,
);

function escapeHtml(text: string): string {
  return text
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function buildGraphOption(): GraphOption {
  nodeMetaMap.clear();

  const categories: Array<{ name: string; itemStyle: { color: string } }> = [];
  const categoryIndexMap = new Map<string, number>();

  const getCategoryIndex = (node: GraphNodeItem): number => {
    const key =
      node.category_id !== null ? `cat:${node.category_id}` : "cat:unclassified";
    const existing = categoryIndexMap.get(key);
    if (existing !== undefined) return existing;

    const isUnclassified = node.category_id === null || !node.category_name;
    const name = isUnclassified ? "未分类" : node.category_name!;
    const color = isUnclassified
      ? UNCLASSIFIED_COLOR
      : CATEGORY_PALETTE[categories.length % CATEGORY_PALETTE.length];

    const nextIndex = categories.length;
    categories.push({ name, itemStyle: { color } });
    categoryIndexMap.set(key, nextIndex);
    return nextIndex;
  };

  const seriesNodes: NonNullable<GraphSeriesOption["data"]> = nodes.value.map(
    (node) => {
      const strId = String(node.id);
      nodeMetaMap.set(strId, node);
      const catIndex = getCategoryIndex(node);
      const symbolSize = Math.min(46, Math.max(18, 18 + node.degree * 4));
      return {
        id: strId,
        name: node.title || "无标题笔记",
        value: node.degree,
        category: catIndex,
        symbolSize,
        label: {
          show: true,
        },
      };
    },
  );

  const seriesLinks: NonNullable<GraphSeriesOption["links"]> = links.value.map(
    (link) => ({
      source: String(link.source),
      target: String(link.target),
    }),
  );

  return {
    tooltip: {
      trigger: "item",
      confine: true,
      backgroundColor: "rgba(255, 255, 255, 0.96)",
      borderColor: "rgba(55, 53, 47, 0.12)",
      borderWidth: 1,
      textStyle: {
        color: "#37352f",
        fontSize: 12,
      },
      formatter: (params: unknown) => {
        const evt = params as {
          dataType?: string;
          data?: { id?: string; source?: string; target?: string };
        };
        if (evt.dataType === "node" && evt.data?.id) {
          const meta = nodeMetaMap.get(evt.data.id);
          if (!meta) return "";
          const title = escapeHtml(meta.title || "无标题笔记");
          const catName = escapeHtml(meta.category_name || "未分类");
          const favText = meta.is_favorite ? " · ★ 已收藏" : "";
          const updatedText = escapeHtml(formatDateTime(meta.updated_at));
          return [
            `<div style="max-width:240px;line-height:1.55;">`,
            `<div style="font-weight:600;font-size:13px;color:#1f2329;margin-bottom:4px;word-break:break-word;">${title}</div>`,
            `<div style="color:#6b6a65;">分类：${catName}${favText}</div>`,
            `<div style="color:#6b6a65;">关联度：${meta.degree} 条连接</div>`,
            `<div style="color:#9b9a97;font-size:11px;margin-top:2px;">更新于 ${updatedText} · 点击打开笔记</div>`,
            `</div>`,
          ].join("");
        }
        if (evt.dataType === "edge" && evt.data?.source && evt.data?.target) {
          const srcTitle = escapeHtml(
            nodeMetaMap.get(String(evt.data.source))?.title || `#${evt.data.source}`,
          );
          const dstTitle = escapeHtml(
            nodeMetaMap.get(String(evt.data.target))?.title || `#${evt.data.target}`,
          );
          return `<div style="font-size:12px;">${srcTitle} → ${dstTitle}</div>`;
        }
        return "";
      },
    },
    legend:
      categories.length > 0
        ? [
            {
              type: "scroll",
              top: 10,
              left: 14,
              right: 14,
              itemWidth: 10,
              itemHeight: 10,
              textStyle: {
                color: "#5f5e58",
                fontSize: 12,
              },
              data: categories.map((c) => c.name),
            },
          ]
        : [],
    series: [
      {
        type: "graph",
        layout: "force",
        top: categories.length > 0 ? 44 : 16,
        bottom: 16,
        left: 16,
        right: 16,
        roam: true,
        draggable: true,
        zoom: 1,
        data: seriesNodes,
        links: seriesLinks,
        categories,
        edgeSymbol: ["none", "arrow"],
        edgeSymbolSize: [4, 7],
        label: {
          show: true,
          position: "bottom",
          distance: 5,
          color: "#37352f",
          fontSize: 11,
          formatter: (p: { name?: string }) => {
            const raw = p.name || "";
            return raw.length > 14 ? `${raw.slice(0, 14)}…` : raw;
          },
        },
        labelLayout: {
          hideOverlap: true,
        },
        lineStyle: {
          color: "rgba(100, 116, 139, 0.35)",
          width: 1.4,
          curveness: 0.14,
        },
        emphasis: {
          focus: "adjacency",
          scale: true,
          lineStyle: {
            width: 2.6,
            color: "#2563eb",
          },
        },
        force: {
          repulsion: 260,
          edgeLength: [80, 160],
          gravity: 0.08,
          friction: 0.6,
        },
      },
    ],
  };
}

async function handleNodeClick(noteId: number) {
  const ok = await notesStore.selectNote(noteId);
  if (!ok) return;
  await router.push("/");
}

function ensureChart(): EChartsType | null {
  const el = chartContainerRef.value;
  if (!el) return null;
  if (!chartInstance) {
    chartInstance = echarts.init(el);
    chartInstance.on("click", (params: ECElementEvent) => {
      if (params.dataType !== "node") return;
      const raw = params.data as { id?: string } | undefined;
      const noteId = Number(raw?.id);
      if (Number.isFinite(noteId) && noteId > 0) {
        void handleNodeClick(noteId);
      }
    });
  }
  return chartInstance;
}

async function renderChart() {
  if (nodes.value.length === 0) {
    chartInstance?.clear();
    return;
  }
  await nextTick();
  const chart = ensureChart();
  if (!chart) return;
  chart.resize();
  chart.setOption(buildGraphOption(), { notMerge: true });
}

function handleResetView() {
  if (!chartInstance || nodes.value.length === 0) return;
  chartInstance.setOption(buildGraphOption(), { notMerge: true });
}

function handleResetFilters() {
  selectedCategory.value = null;
  includeIsolated.value = true;
}

async function loadGraph() {
  const seq = ++graphSeq;
  loading.value = true;
  errorMessage.value = null;

  const params: GraphQueryParams = {
    include_isolated: includeIsolated.value,
  };
  if (selectedCategory.value !== null) {
    params.category = selectedCategory.value;
  }

  try {
    const res = await fetchGraphApi(params);
    if (seq !== graphSeq) return;
    nodes.value = res.nodes;
    links.value = res.links;
  } catch (err: unknown) {
    if (seq !== graphSeq) return;
    errorMessage.value = extractApiError(err, "加载知识图谱失败");
    nodes.value = [];
    links.value = [];
  } finally {
    if (seq === graphSeq) {
      loading.value = false;
      await renderChart();
    }
  }
}

watch([selectedCategory, includeIsolated], () => {
  void loadGraph();
});

onMounted(() => {
  if (chartContainerRef.value && typeof ResizeObserver !== "undefined") {
    resizeObserver = new ResizeObserver(() => {
      chartInstance?.resize();
    });
    resizeObserver.observe(chartContainerRef.value);
  }
  void loadGraph();
});

onUnmounted(() => {
  graphSeq += 1;
  resizeObserver?.disconnect();
  resizeObserver = null;
  chartInstance?.dispose();
  chartInstance = null;
  nodeMetaMap.clear();
});
</script>

<template>
  <WorkbenchPageShell page-title="知识图谱">
    <template #topbar-actions>
      <span class="graph-stat-pill">
        {{ nodes.length }} 篇笔记 · {{ links.length }} 条关联
      </span>
    </template>

    <div class="graph-page-container">
      <!-- 图谱筛选与视角工具栏 -->
      <section class="graph-toolbar" aria-label="图谱筛选与控制">
        <div class="toolbar-left">
          <div class="toolbar-control">
            <span class="toolbar-label">分类</span>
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
              class="graph-category-select"
            />
          </div>

          <div class="toolbar-control">
            <el-switch
              v-model="includeIsolated"
              size="small"
              active-text="显示孤立节点"
            />
          </div>
        </div>

        <div class="toolbar-right">
          <el-button
            size="small"
            plain
            :icon="Aim"
            :disabled="nodes.length === 0 || loading"
            @click="handleResetView"
          >
            重置视角
          </el-button>
          <el-button
            size="small"
            plain
            :icon="Refresh"
            :loading="loading"
            @click="loadGraph"
          >
            刷新
          </el-button>
        </div>
      </section>

      <!-- 图谱画布容器（独立交互与滚轮缩放隔离） -->
      <div class="graph-stage-card">
        <div
          ref="chartContainerRef"
          v-show="!loading && !errorMessage && nodes.length > 0"
          class="graph-canvas"
          aria-label="知识图谱交互画布"
        />

        <div v-if="loading" class="graph-overlay-state">
          <el-skeleton :rows="6" animated class="graph-skeleton" />
        </div>

        <div v-else-if="errorMessage" class="graph-overlay-state">
          <div class="graph-empty-card">
            <p class="empty-title">知识图谱加载失败</p>
            <p class="empty-desc">{{ errorMessage }}</p>
            <el-button type="primary" plain @click="loadGraph">重新加载</el-button>
          </div>
        </div>

        <div v-else-if="nodes.length === 0" class="graph-overlay-state">
          <div class="graph-empty-card">
            <el-icon class="empty-icon"><Share /></el-icon>
            <p class="empty-title">
              {{ hasFilter ? "当前筛选条件下暂无图谱节点" : "暂无知识图谱数据" }}
            </p>
            <p class="empty-desc">
              {{
                hasFilter
                  ? "可尝试切换到全部分类，或开启「显示孤立节点」查看更多笔记。"
                  : "在笔记正文中使用 [[标题]] 建立双向链接，即可在此可视化探索知识关联网络。"
              }}
            </p>
            <el-button
              v-if="hasFilter"
              type="primary"
              plain
              size="small"
              @click="handleResetFilters"
            >
              重置筛选条件
            </el-button>
          </div>
        </div>

        <div
          v-if="!loading && !errorMessage && nodes.length > 0"
          class="graph-hint-bar"
        >
          <span>滚轮缩放 · 拖拽平移或调整节点 · 悬停高亮邻接 · 点击节点打开笔记</span>
        </div>
      </div>
    </div>
  </WorkbenchPageShell>
</template>

<style scoped>
.graph-stat-pill {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: rgba(55, 53, 47, 0.06);
  color: #5f5e58;
  font-size: 12px;
  font-weight: 500;
}

.graph-page-container {
  flex: 1;
  min-height: 0;
  padding: 14px 18px 16px;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
}

.graph-toolbar {
  flex-shrink: 0;
  padding: 10px 14px;
  border-radius: 14px;
  background-color: #fafaf9;
  border: 1px solid rgba(55, 53, 47, 0.08);
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px 14px;
}

.toolbar-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 16px;
}

.toolbar-control {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.toolbar-label {
  font-size: 12px;
  color: #787774;
  flex-shrink: 0;
}

.graph-category-select {
  width: 180px;
}

.graph-category-select :deep(.el-select__wrapper) {
  border-radius: 10px;
}

.toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.toolbar-right :deep(.el-button + .el-button) {
  margin-left: 0;
}

.graph-stage-card {
  position: relative;
  flex: 1;
  min-height: 0;
  border-radius: 16px;
  border: 1px solid rgba(55, 53, 47, 0.08);
  background: radial-gradient(circle at 50% 45%, #ffffff 0%, #fafaf9 100%);
  overflow: hidden;
  overscroll-behavior: contain;
}

.graph-canvas {
  width: 100%;
  height: 100%;
  overscroll-behavior: contain;
}

.graph-overlay-state {
  position: absolute;
  inset: 0;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background-color: rgba(255, 255, 255, 0.92);
}

.graph-skeleton {
  width: min(560px, 100%);
}

.graph-empty-card {
  max-width: 420px;
  padding: 28px 24px;
  border-radius: 16px;
  background-color: #fafaf9;
  border: 1px solid rgba(55, 53, 47, 0.07);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.empty-icon {
  font-size: 28px;
  color: #9b9a97;
}

.empty-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: #37352f;
}

.empty-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: #787774;
}

.graph-hint-bar {
  position: absolute;
  left: 12px;
  bottom: 10px;
  pointer-events: none;
  padding: 4px 10px;
  border-radius: 999px;
  background-color: rgba(255, 255, 255, 0.86);
  border: 1px solid rgba(55, 53, 47, 0.07);
  font-size: 11px;
  color: #8f8e88;
}

@media (max-width: 767px) {
  .graph-page-container {
    padding: 10px 10px 12px;
    gap: 10px;
  }

  .graph-toolbar {
    padding: 10px 12px;
  }

  .graph-category-select {
    width: 146px;
  }

  .graph-hint-bar {
    display: none;
  }
}
</style>
