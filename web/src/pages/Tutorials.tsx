import {
  CirclePlay,
  ExternalLink,
  Maximize2,
  QrCode,
  RefreshCw,
  ScanQrCode,
} from "lucide-react";
import { useState } from "react";
import { api, ApiError } from "../lib/api";
import { useTutorials } from "../lib/queries";
import type { Tutorial } from "../lib/types";
import { toast } from "../stores/toasts";
import {
  Badge,
  Button,
  Card,
  CardBody,
  EmptyState,
  InlineAlert,
  Modal,
  Spinner,
  usePageMeta,
} from "../components/ui";

/**
 * `#/tutorials` — ordered video-tutorial list. Everything (titles, Douyin
 * links, QR images) comes from `GET /api/tutorials`, which reads the bundled
 * `resources/tutorials/manifest.json`; nothing is hardcoded in the frontend.
 */
export function TutorialsPage() {
  usePageMeta("使用教程", "按顺序查看每一集视频教程，扫码或在浏览器中打开");
  const { data, isPending, isError, error, refetch } = useTutorials();
  const [preview, setPreview] = useState<Tutorial | null>(null);
  const [opening, setOpening] = useState<string | null>(null);

  const tutorials = data ?? [];

  const openVideo = async (item: Tutorial) => {
    setOpening(item.id);
    try {
      const result = await api.openExternal(item.url);
      if (!result.ok) {
        toast.error("无法打开浏览器", "系统未接受打开外部链接的请求。");
      }
    } catch (err) {
      const detail =
        err instanceof ApiError ? err.detail || err.message : err instanceof Error ? err.message : "";
      toast.error("无法打开浏览器", detail || "请稍后重试。");
    } finally {
      setOpening(null);
    }
  };

  return (
    <div className="page tutorials-page">
      <Card className="tutorials-head">
        <CardBody>
          <div className="workbench-head">
            <div>
              <h2>
                <CirclePlay size={18} /> 使用教程
              </h2>
              <p className="muted small">
                按集数顺序排列。点击卡片在浏览器中打开视频，或点击「二维码」用抖音扫码观看。
              </p>
            </div>
            <Button
              variant="ghost"
              size="sm"
              icon={<RefreshCw size={14} />}
              loading={isPending}
              onClick={() => void refetch()}
            >
              刷新
            </Button>
          </div>
        </CardBody>
      </Card>

      {isPending && (
        <div className="tutorials-loading" role="status">
          <Spinner size={16} /> 正在读取教程清单…
        </div>
      )}

      {isError && (
        <InlineAlert
          tone="danger"
          title="教程清单读取失败"
          actions={
            <Button variant="secondary" size="sm" onClick={() => void refetch()}>
              重试
            </Button>
          }
        >
          {error instanceof ApiError ? error.message : "内置教程资源不可用，请重新安装或重新构建应用。"}
        </InlineAlert>
      )}

      {!isPending && !isError && tutorials.length === 0 && (
        <EmptyState
          icon={<QrCode size={22} />}
          title="暂无教程"
          description="内置教程清单为空。"
        />
      )}

      {tutorials.length > 0 && (
        <ol className="tutorial-grid" aria-label="视频教程列表">
          {tutorials.map((item, index) => (
            <li key={item.id}>
              <Card className="tutorial-card">
                <CardBody>
                  <button
                    type="button"
                    className="tutorial-qr"
                    onClick={() => setPreview(item)}
                    aria-label={`放大第 ${index + 1} 集二维码`}
                    title="点击放大二维码"
                  >
                    <span className="tutorial-qr-frame">
                      <img
                        src={item.imageUrl}
                        alt={`第 ${index + 1} 集教程二维码`}
                        width={400}
                        height={400}
                        loading="lazy"
                        decoding="async"
                      />
                    </span>
                    <span className="tutorial-qr-hint" aria-hidden>
                      <Maximize2 size={13} /> 点击放大扫码
                    </span>
                  </button>
                  <div className="tutorial-meta">
                    <div className="tutorial-meta-top">
                      <Badge tone="accent">第 {index + 1} 集</Badge>
                      <span className="tutorial-id mono">{item.id}</span>
                    </div>
                    <h3 className="tutorial-title" title={item.title}>
                      {item.title}
                    </h3>
                    <div className="tutorial-actions">
                      <Button
                        variant="primary"
                        size="sm"
                        icon={<ExternalLink size={14} />}
                        loading={opening === item.id}
                        onClick={() => void openVideo(item)}
                      >
                        打开视频
                      </Button>
                      <Button
                        variant="ghost"
                        size="sm"
                        icon={<ScanQrCode size={14} />}
                        onClick={() => setPreview(item)}
                      >
                        二维码
                      </Button>
                    </div>
                  </div>
                </CardBody>
              </Card>
            </li>
          ))}
        </ol>
      )}

      <Modal
        open={preview !== null}
        onOpenChange={(open) => {
          if (!open) setPreview(null);
        }}
        title={preview ? preview.title : "教程二维码"}
        description="使用抖音扫描下方二维码即可观看这一集视频。"
        size="md"
        footer={
          preview ? (
            <>
              <Button variant="ghost" onClick={() => setPreview(null)}>
                关闭
              </Button>
              <Button
                variant="primary"
                icon={<ExternalLink size={14} />}
                loading={opening === preview.id}
                onClick={() => void openVideo(preview)}
              >
                在浏览器中打开
              </Button>
            </>
          ) : undefined
        }
      >
        {preview && (
          <div className="tutorial-qr-large">
            <img src={preview.imageUrl} alt={`${preview.title} 二维码`} width={400} height={400} />
            <p className="muted small">打开抖音 → 扫一扫 → 选择相册中的二维码，或直接对准屏幕扫描。</p>
          </div>
        )}
      </Modal>
    </div>
  );
}
