import { ArrowLeft, Wand2 } from "lucide-react";
import { Button, Card, CardBody, usePageMeta } from "../components/ui";
import { PromptAssistantPanel } from "../components/prompt/PromptAssistantPanel";
import { applyPromptToWorkbench } from "../lib/workbenchPrompt";
import { toast } from "../stores/toasts";

export function PromptAssistantPage({ onNavigate }: { onNavigate: (hash: string) => void }) {
  usePageMeta("提示词助手", "把简短描述编译成 MiniMax H3 规范提示词");

  return (
    <div className="page">
      <Card>
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2 className="row gap-2">
                <Wand2 size={18} /> 提示词助手
              </h2>
              <p className="muted small">
                支持 T2VA / I2VA / FL2VA / L2VA / Ref2VA；云端走自定义 OpenAI 兼容端点，
                本地走 llama.cpp。参考素材可先做素材理解，生成只在你点击“生成”时发生。
              </p>
            </div>
            <Button variant="ghost" icon={<ArrowLeft size={14} />} onClick={() => onNavigate("#/tools")}>
              返回工具
            </Button>
          </div>
        </CardBody>
      </Card>

      <PromptAssistantPanel
        spec={null}
        onOpenSettings={() => onNavigate("#/settings/prompt")}
        onApply={async (text) => {
          const result = await applyPromptToWorkbench(text);
          if (result.ok) {
            toast.success("提示词已写入主草稿", "已跳转到工作台；模式与素材未改动");
            onNavigate("#/generate");
          } else if (result.reason === "ideogram") {
            toast.error(
              "Ideogram 草稿使用自然语言提示词",
              "H3 提示词助手的结果不会写入 ideogram 草稿；请在工作台手写提示词",
            );
          } else {
            toast.error("没有可写入的草稿", "请先打开工作台创建或载入草稿");
          }
        }}
      />
    </div>
  );
}
