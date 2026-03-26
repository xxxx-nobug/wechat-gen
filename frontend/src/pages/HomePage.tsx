import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  Button,
  Card,
  Divider,
  Drawer,
  Empty,
  Input,
  Layout,
  List,
  Modal,
  Popconfirm,
  Select,
  Space,
  Spin,
  Tag,
  Tooltip,
  Typography,
  message,
} from 'antd';
import {
  DeleteOutlined,
  FileTextOutlined,
  HistoryOutlined,
  KeyOutlined,
  LoginOutlined,
  LogoutOutlined,
  PlusOutlined,
  ReloadOutlined,
  SearchOutlined,
  UserOutlined,
} from '@ant-design/icons';
import type { Session } from '@supabase/supabase-js';
import { marked } from 'marked';
import { useNavigate } from 'react-router-dom';

import { isSupabaseConfigured, supabase } from '../lib/supabase';
import { deleteArticleRun, getArticleRun, listArticleRuns } from '../services/history';
import { getUserProfile, upsertUserProfile } from '../services/profile';
import { getArticleRunNodeOutput, listArticleRunNodes } from '../services/run-nodes';
import type { ArticleRunRecord, ArticleRunStatus } from '../types/history';
import type { UserProfile } from '../types/profile';
import type { ArticleRunNodeRecord } from '../types/run-node';
import './HomePage.css';

const { Header, Content } = Layout;
const { Title, Text, Paragraph } = Typography;

const escapeHtml = (value: string): string =>
  value
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');

const renderMarkdown = (content: string): string => {
  const parsed = marked.parse(escapeHtml(content || ''), {
    gfm: true,
    breaks: true,
  });
  return typeof parsed === 'string' ? parsed : '';
};

const getDefaultDisplayName = (email?: string | null): string => {
  if (!email) {
    return '用户';
  }
  const [prefix] = email.split('@');
  return prefix || email;
};

const REF_ITER_RE = /^refiner_iter(\d+)$/;
const VERIFY_ITER_RE = /^critic_verify_iter(\d+)$/;

const getNodeStage = (nodeId: string): number => {
  if (nodeId === 'planner') {
    return 1;
  }
  if (nodeId === 'writer') {
    return 2;
  }
  if (nodeId === 'critic_plan') {
    return 3;
  }
  if (REF_ITER_RE.test(nodeId)) {
    return 4;
  }
  if (VERIFY_ITER_RE.test(nodeId)) {
    return 5;
  }
  if (nodeId === 'guided') {
    return 6;
  }
  if (nodeId === 'diagram') {
    return 7;
  }
  if (nodeId === 'final') {
    return 8;
  }
  return 99;
};

const sortRunNodes = (rows: ArticleRunNodeRecord[]): ArticleRunNodeRecord[] => {
  return [...rows].sort((a, b) => {
    const stageDiff = getNodeStage(a.node_id) - getNodeStage(b.node_id);
    if (stageDiff !== 0) {
      return stageDiff;
    }
    const iterA = a.iteration ?? 0;
    const iterB = b.iteration ?? 0;
    if (iterA !== iterB) {
      return iterA - iterB;
    }
    return a.node_id.localeCompare(b.node_id);
  });
};

const statusTag = (status: ArticleRunStatus) => {
  if (status === 'completed') {
    return <Tag color="success">已完成</Tag>;
  }
  if (status === 'running') {
    return <Tag color="#1f8f72">执行中</Tag>;
  }
  if (status === 'waiting_for_input') {
    return <Tag color="#3f9d88">等待确认</Tag>;
  }
  if (status === 'failed') {
    return <Tag color="error">失败</Tag>;
  }
  if (status === 'stopped') {
    return <Tag color="warning">已停止</Tag>;
  }
  return <Tag>初始化</Tag>;
};

const nodeStatusTag = (status: ArticleRunNodeRecord['status']) => {
  if (status === 'completed') {
    return <Tag color="success">执行完成</Tag>;
  }
  if (status === 'running') {
    return <Tag color="#1f8f72">执行中</Tag>;
  }
  if (status === 'waiting') {
    return <Tag color="#3f9d88">等待确认</Tag>;
  }
  if (status === 'error') {
    return <Tag color="error">执行失败</Tag>;
  }
  if (status === 'skipped') {
    return <Tag color="warning">已跳过</Tag>;
  }
  return <Tag>待执行</Tag>;
};

interface HomePageProps {
  session: Session | null;
  onSignOut: () => Promise<void>;
}

function HomePage({ session, onSignOut }: HomePageProps) {
  const navigate = useNavigate();
  const openNewStudio = () => navigate('/studio?new=1');

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [displayName, setDisplayName] = useState('');
  const [authModalOpen, setAuthModalOpen] = useState(false);
  const [authLoading, setAuthLoading] = useState(false);
  const [isSignUp, setIsSignUp] = useState(false);
  const [profile, setProfile] = useState<UserProfile | null>(null);
  const [resetModalOpen, setResetModalOpen] = useState(false);
  const [resetEmail, setResetEmail] = useState('');
  const [resetLoading, setResetLoading] = useState(false);
  const [changePwdOpen, setChangePwdOpen] = useState(false);
  const [newPassword, setNewPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [changePwdLoading, setChangePwdLoading] = useState(false);

  const [records, setRecords] = useState<ArticleRunRecord[]>([]);
  const [recordsLoading, setRecordsLoading] = useState(false);
  const [keyword, setKeyword] = useState('');
  const [statusFilter, setStatusFilter] = useState<'all' | ArticleRunStatus>('all');
  const [historyPage, setHistoryPage] = useState(1);
  const [historyPageSize, setHistoryPageSize] = useState(10);
  const [selectedRecord, setSelectedRecord] = useState<ArticleRunRecord | null>(null);
  const [selectedRecordDetail, setSelectedRecordDetail] = useState<ArticleRunRecord | null>(null);
  const [selectedRecordDetailLoading, setSelectedRecordDetailLoading] = useState(false);
  const [runNodes, setRunNodes] = useState<ArticleRunNodeRecord[]>([]);
  const [runNodesLoading, setRunNodesLoading] = useState(false);
  const [selectedRunNodeId, setSelectedRunNodeId] = useState<string | null>(null);
  const [selectedRunNodeMarkdown, setSelectedRunNodeMarkdown] = useState<string | null>(null);
  const [selectedRunNodeMarkdownLoading, setSelectedRunNodeMarkdownLoading] = useState(false);

  const loadRecords = useCallback(async () => {
    if (!session?.user?.id) {
      setRecords([]);
      return;
    }

    setRecordsLoading(true);
    try {
      const rows = await listArticleRuns(session.user.id);
      setRecords(rows);
    } catch (error) {
      message.error(`加载历史记录失败: ${error instanceof Error ? error.message : 'unknown'}`);
    } finally {
      setRecordsLoading(false);
    }
  }, [session?.user?.id]);

  useEffect(() => {
    void loadRecords();
  }, [loadRecords]);

  useEffect(() => {
    if (!session?.user?.id) {
      setProfile(null);
      return;
    }

    let cancelled = false;
    const loadProfile = async () => {
      try {
        let row = await getUserProfile(session.user.id);
        if (!row) {
          await upsertUserProfile({
            id: session.user.id,
            email: session.user.email || '',
            display_name:
              (session.user.user_metadata?.display_name as string | undefined) ||
              getDefaultDisplayName(session.user.email),
          });
          row = await getUserProfile(session.user.id);
        }
        if (!cancelled) {
          setProfile(row);
        }
      } catch (error) {
        if (!cancelled) {
          message.warning(`用户资料加载失败: ${error instanceof Error ? error.message : 'unknown'}`);
        }
      }
    };

    void loadProfile();
    return () => {
      cancelled = true;
    };
  }, [session?.user?.email, session?.user?.id, session?.user?.user_metadata]);

  const filteredRecords = useMemo(() => {
    return records.filter(item => {
      if (statusFilter !== 'all' && item.status !== statusFilter) {
        return false;
      }

      if (!keyword.trim()) {
        return true;
      }

      const q = keyword.trim().toLowerCase();
      return [item.title, item.topic, item.run_id]
        .filter(Boolean)
        .some(value => String(value).toLowerCase().includes(q));
    });
  }, [keyword, records, statusFilter]);

  useEffect(() => {
    setHistoryPage(1);
  }, [keyword, statusFilter]);

  useEffect(() => {
    const maxPage = Math.max(1, Math.ceil(filteredRecords.length / historyPageSize));
    if (historyPage > maxPage) {
      setHistoryPage(maxPage);
    }
  }, [filteredRecords.length, historyPage, historyPageSize]);

  useEffect(() => {
    if (!selectedRecord?.run_id || !session?.user?.id) {
      setSelectedRecordDetail(null);
      setSelectedRecordDetailLoading(false);
      return;
    }

    let cancelled = false;
    const loadRecordDetail = async () => {
      setSelectedRecordDetailLoading(true);
      setSelectedRecordDetail(null);
      try {
        const row = await getArticleRun(session.user.id, selectedRecord.run_id);
        if (!cancelled) {
          setSelectedRecordDetail(row || null);
        }
      } catch (error) {
        if (!cancelled) {
          message.warning(`任务详情加载失败: ${error instanceof Error ? error.message : 'unknown'}`);
        }
      } finally {
        if (!cancelled) {
          setSelectedRecordDetailLoading(false);
        }
      }
    };

    void loadRecordDetail();
    return () => {
      cancelled = true;
    };
  }, [selectedRecord?.run_id, session?.user?.id]);

  useEffect(() => {
    if (!selectedRecord?.run_id || !session?.user?.id) {
      setRunNodes([]);
      setSelectedRunNodeId(null);
      setSelectedRunNodeMarkdown(null);
      setSelectedRunNodeMarkdownLoading(false);
      return;
    }

    let cancelled = false;
    const loadRunNodes = async () => {
      setRunNodesLoading(true);
      try {
        const rows = await listArticleRunNodes(session.user.id, selectedRecord.run_id);
        if (cancelled) {
          return;
        }
        const sorted = sortRunNodes(rows);
        setRunNodes(sorted);
        setSelectedRunNodeId(sorted[0]?.node_id || null);
        setSelectedRunNodeMarkdown(null);
      } catch (error) {
        if (!cancelled) {
          message.warning(`节点记录加载失败: ${error instanceof Error ? error.message : 'unknown'}`);
          setRunNodes([]);
          setSelectedRunNodeId(null);
          setSelectedRunNodeMarkdown(null);
        }
      } finally {
        if (!cancelled) {
          setRunNodesLoading(false);
        }
      }
    };

    void loadRunNodes();
    return () => {
      cancelled = true;
    };
  }, [selectedRecord?.run_id, session?.user?.id]);

  useEffect(() => {
    if (!selectedRecord?.run_id || !selectedRunNodeId || !session?.user?.id) {
      setSelectedRunNodeMarkdown(null);
      setSelectedRunNodeMarkdownLoading(false);
      return;
    }

    let cancelled = false;
    const loadNodeMarkdown = async () => {
      setSelectedRunNodeMarkdownLoading(true);
      try {
        const markdown = await getArticleRunNodeOutput(session.user.id, selectedRecord.run_id, selectedRunNodeId);
        if (!cancelled) {
          setSelectedRunNodeMarkdown(markdown);
        }
      } catch (error) {
        if (!cancelled) {
          message.warning(`节点内容加载失败: ${error instanceof Error ? error.message : 'unknown'}`);
          setSelectedRunNodeMarkdown(null);
        }
      } finally {
        if (!cancelled) {
          setSelectedRunNodeMarkdownLoading(false);
        }
      }
    };

    void loadNodeMarkdown();
    return () => {
      cancelled = true;
    };
  }, [selectedRecord?.run_id, selectedRunNodeId, session?.user?.id]);

  const handleSignIn = async () => {
    if (!supabase) {
      message.error('Supabase 未配置');
      return;
    }
    if (!email.trim() || !password.trim()) {
      message.warning('请填写邮箱和密码');
      return;
    }

    setAuthLoading(true);
    try {
      if (isSignUp) {
        const { error } = await supabase.auth.signUp({
          email: email.trim(),
          password,
          options: {
            data: {
              display_name: displayName.trim() || getDefaultDisplayName(email),
            },
          },
        });
        if (error) {
          throw error;
        }
        message.success('注册成功，请检查邮箱完成验证后登录');
        setAuthModalOpen(false);
      } else {
        const { error } = await supabase.auth.signInWithPassword({
          email: email.trim(),
          password,
        });
        if (error) {
          throw error;
        }
        message.success('登录成功');
        setAuthModalOpen(false);
      }
    } catch (error) {
      message.error(`认证失败: ${error instanceof Error ? error.message : 'unknown'}`);
    } finally {
      setAuthLoading(false);
    }
  };

  const handleDeleteRecord = async (runId: string) => {
    if (!session?.user?.id) {
      return;
    }

    try {
      await deleteArticleRun(session.user.id, runId);
      setRecords(prev => prev.filter(item => item.run_id !== runId));
      if (selectedRecord?.run_id === runId) {
        setSelectedRecord(null);
        setRunNodes([]);
        setSelectedRunNodeId(null);
      }
      message.success('记录已删除');
    } catch (error) {
      message.error(`删除失败: ${error instanceof Error ? error.message : 'unknown'}`);
    }
  };

  const handleSendResetEmail = async () => {
    if (!supabase) {
      message.error('Supabase 未配置');
      return;
    }
    const targetEmail = resetEmail.trim();
    if (!targetEmail) {
      message.warning('请输入邮箱');
      return;
    }

    setResetLoading(true);
    try {
      const { error } = await supabase.auth.resetPasswordForEmail(targetEmail, {
        redirectTo: `${window.location.origin}/`,
      });
      if (error) {
        throw error;
      }
      message.success('已发送重置密码邮件，请前往邮箱操作');
      setResetModalOpen(false);
    } catch (error) {
      message.error(`重置邮件发送失败: ${error instanceof Error ? error.message : 'unknown'}`);
    } finally {
      setResetLoading(false);
    }
  };

  const handleChangePassword = async () => {
    if (!supabase) {
      message.error('Supabase 未配置');
      return;
    }
    if (!newPassword.trim() || !confirmPassword.trim()) {
      message.warning('请填写新密码并确认');
      return;
    }
    if (newPassword.length < 8) {
      message.warning('新密码至少 8 位');
      return;
    }
    if (newPassword !== confirmPassword) {
      message.warning('两次输入的密码不一致');
      return;
    }

    setChangePwdLoading(true);
    try {
      const { error } = await supabase.auth.updateUser({ password: newPassword });
      if (error) {
        throw error;
      }
      message.success('密码已更新');
      setChangePwdOpen(false);
      setNewPassword('');
      setConfirmPassword('');
    } catch (error) {
      message.error(`修改密码失败: ${error instanceof Error ? error.message : 'unknown'}`);
    } finally {
      setChangePwdLoading(false);
    }
  };

  const selectedRunNode = useMemo(() => {
    if (!selectedRunNodeId) {
      return null;
    }
    return runNodes.find(node => node.node_id === selectedRunNodeId) || null;
  }, [runNodes, selectedRunNodeId]);

  const activeRecord = selectedRecordDetail || selectedRecord;

  const markdownHtml = useMemo(() => {
    const markdown = selectedRunNodeMarkdown || activeRecord?.final_markdown || activeRecord?.outline_markdown || '';
    return renderMarkdown(markdown);
  }, [activeRecord?.final_markdown, activeRecord?.outline_markdown, selectedRunNodeMarkdown]);

  return (
    <Layout className="home-layout">
      <Header className="home-header">
        <div className="home-brand">
          <HistoryOutlined />
          <Title level={4} style={{ margin: 0 }}>
            WeChat Workflow Hub
          </Title>
        </div>

        <Space>
          {session ? (
            <>
              <Tag icon={<UserOutlined />}>
                {profile?.display_name || getDefaultDisplayName(session.user.email)} ({session.user.email})
              </Tag>
              <Button icon={<PlusOutlined />} type="primary" onClick={openNewStudio}>
                新建工作流
              </Button>
              <Button
                icon={<KeyOutlined />}
                onClick={() => {
                  setChangePwdOpen(true);
                }}
              >
                修改密码
              </Button>
              <Button
                icon={<LogoutOutlined />}
                onClick={() => {
                  void onSignOut();
                }}
              >
                退出登录
              </Button>
            </>
          ) : (
            <>
              <Tag icon={<UserOutlined />}>访客模式</Tag>
              <Button icon={<PlusOutlined />} type="primary" onClick={openNewStudio}>
                直接使用
              </Button>
              {isSupabaseConfigured ? (
                <Button
                  icon={<LoginOutlined />}
                  onClick={() => {
                    setIsSignUp(false);
                    setAuthModalOpen(true);
                  }}
                >
                  登录/注册
                </Button>
              ) : (
                <Tooltip title="Supabase 未配置，登录功能不可用">
                  <Button icon={<LoginOutlined />} disabled>
                    登录/注册
                  </Button>
                </Tooltip>
              )}
            </>
          )}
        </Space>
      </Header>

      <Content className="home-content">
        {!isSupabaseConfigured && (
          <Card className="setup-card" bordered>
            <Title level={5}>Supabase 未配置</Title>
            <Paragraph>
              请在 <code>frontend/.env</code> 配置 <code>VITE_SUPABASE_URL</code> 和{' '}
              <code>VITE_SUPABASE_ANON_KEY</code>，然后重启前端服务。
            </Paragraph>
          </Card>
        )}

        {!session && (
          <Card className="guest-card" bordered>
            <Title level={5}>访客可直接使用</Title>
            <Paragraph type="secondary">
              不登录也可以进入工作台并执行流程。登录后才会把执行记录保存到你的个人历史。
            </Paragraph>
            <Space wrap>
              <Button type="primary" icon={<PlusOutlined />} onClick={openNewStudio}>
                进入工作台
              </Button>
              {isSupabaseConfigured ? (
                <Button
                  icon={<LoginOutlined />}
                  onClick={() => {
                    setIsSignUp(false);
                    setAuthModalOpen(true);
                  }}
                >
                  登录后记录历史
                </Button>
              ) : (
                <Button icon={<LoginOutlined />} disabled>
                  登录功能未配置
                </Button>
              )}
            </Space>
          </Card>
        )}

        {session && (
          <Card className="history-card" bordered>
            <div className="history-toolbar">
              <Input
                allowClear
                prefix={<SearchOutlined />}
                placeholder="按标题、主题、Run ID 搜索"
                value={keyword}
                onChange={event => setKeyword(event.target.value)}
                style={{ width: 320 }}
              />

              <Space>
                <Select
                  value={statusFilter}
                  style={{ width: 170 }}
                  onChange={value => setStatusFilter(value)}
                  options={[
                    { label: '全部状态', value: 'all' },
                    { label: '执行中', value: 'running' },
                    { label: '等待确认', value: 'waiting_for_input' },
                    { label: '已完成', value: 'completed' },
                    { label: '失败', value: 'failed' },
                    { label: '已停止', value: 'stopped' },
                  ]}
                />
                <Tooltip title="刷新列表">
                  <Button icon={<ReloadOutlined />} onClick={() => void loadRecords()} />
                </Tooltip>
              </Space>
            </div>

            {recordsLoading ? (
              <div className="history-loading">
                <Spin />
              </div>
            ) : filteredRecords.length === 0 ? (
              <Empty description="暂无历史记录" />
            ) : (
              <List
                dataSource={filteredRecords}
                pagination={{
                  current: historyPage,
                  pageSize: historyPageSize,
                  total: filteredRecords.length,
                  showSizeChanger: true,
                  pageSizeOptions: ['10', '20', '50'],
                  showTotal: (total, range) => `第 ${range[0]}-${range[1]} 条 / 共 ${total} 条`,
                  onChange: (page, pageSize) => {
                    if (pageSize !== historyPageSize) {
                      setHistoryPageSize(pageSize);
                      setHistoryPage(1);
                      return;
                    }
                    setHistoryPage(page);
                  },
                }}
                renderItem={item => {
                  const titleText =
                    item.title || item.topic || (item.prompt ? item.prompt.slice(0, 36).trim() : '') || '(未命名任务)';
                  return (
                    <List.Item
                      className="history-item"
                      actions={[
                        <Button key="open" type="link" icon={<FileTextOutlined />} onClick={() => setSelectedRecord(item)}>
                          查看内容
                        </Button>,
                        <Popconfirm
                          key="delete"
                          title="确认删除这条记录？"
                          onConfirm={() => void handleDeleteRecord(item.run_id)}
                          okText="删除"
                          cancelText="取消"
                        >
                          <Button type="link" danger icon={<DeleteOutlined />}>
                            删除
                          </Button>
                        </Popconfirm>,
                        <Button key="studio" type="link" onClick={() => navigate(`/studio?run_id=${encodeURIComponent(item.run_id)}`)}>
                          进入工作台
                        </Button>,
                      ]}
                    >
                      <List.Item.Meta
                        title={
                          <Space size={8}>
                            <span>{titleText}</span>
                            {statusTag(item.status)}
                          </Space>
                        }
                        description={
                          <Space size={12} wrap>
                            <Text type="secondary">Run: {item.run_id}</Text>
                            <Text type="secondary">模式: {item.mode === 'interactive' ? '交互' : '自动'}</Text>
                            <Text type="secondary">创建: {new Date(item.created_at).toLocaleString()}</Text>
                            {item.publish && <Tag color="#2f9a7f">已启用发布</Tag>}
                          </Space>
                        }
                      />
                    </List.Item>
                  );
                }}
              />
            )}
          </Card>
        )}
      </Content>

      <Drawer
        title={activeRecord?.title || activeRecord?.topic || '记录详情'}
        placement="right"
        width={560}
        open={Boolean(selectedRecord)}
        onClose={() => {
          setSelectedRecord(null);
          setSelectedRecordDetail(null);
          setSelectedRunNodeMarkdown(null);
        }}
      >
        {!selectedRecord ? null : (
          <div className="record-drawer-body">
            <Space size={8} wrap>
              {activeRecord && statusTag(activeRecord.status)}
              <Tag>Run: {activeRecord?.run_id || selectedRecord.run_id}</Tag>
              <Tag>{(activeRecord?.mode || selectedRecord.mode) === 'interactive' ? '交互模式' : '自动模式'}</Tag>
            </Space>

            {selectedRecordDetailLoading ? (
              <div className="history-loading">
                <Spin />
              </div>
            ) : runNodesLoading ? (
              <div className="history-loading">
                <Spin />
              </div>
            ) : runNodes.length > 0 ? (
              <div className="run-node-selector">
                <Select
                  value={selectedRunNodeId || undefined}
                  style={{ width: '100%' }}
                  onChange={value => setSelectedRunNodeId(value)}
                  options={runNodes.map(node => ({
                    value: node.node_id,
                    label: `${node.node_name || node.node_id}${node.iteration ? ` · 第${node.iteration}轮` : ''}`,
                  }))}
                />
                {selectedRunNode && (
                  <Space size={8} wrap style={{ marginTop: 8 }}>
                    {nodeStatusTag(selectedRunNode.status)}
                    {selectedRunNode.output_type && <Tag color="#2f9a7f">{selectedRunNode.output_type}</Tag>}
                    {selectedRunNode.message && <Text type="secondary">{selectedRunNode.message}</Text>}
                  </Space>
                )}
              </div>
            ) : (
              <Text type="secondary">未查询到节点级历史输出，展示运行汇总内容。</Text>
            )}

            {activeRecord?.error_message && (
              <Card size="small" className="record-error">
                {activeRecord.error_message}
              </Card>
            )}

            {selectedRunNodeMarkdownLoading ? (
              <div className="history-loading">
                <Spin />
              </div>
            ) : markdownHtml ? (
              <div className="markdown-rendered" dangerouslySetInnerHTML={{ __html: markdownHtml }} />
            ) : (
              <Empty description="暂无可展示的 Markdown 内容" />
            )}
          </div>
        )}
      </Drawer>

      <Modal
        title={isSignUp ? '注册账号' : '账号登录'}
        open={authModalOpen}
        onCancel={() => setAuthModalOpen(false)}
        footer={null}
      >
        <Text type="secondary">登录后可查看并管理该账号下的历史文章记录。</Text>

        <div className="auth-form">
          {isSignUp && (
            <Input
              size="large"
              placeholder="昵称（可选）"
              value={displayName}
              onChange={event => setDisplayName(event.target.value)}
              autoComplete="nickname"
            />
          )}
          <Input
            size="large"
            placeholder="邮箱"
            value={email}
            onChange={event => setEmail(event.target.value)}
            autoComplete="email"
          />
          <Input.Password
            size="large"
            placeholder="密码"
            value={password}
            onChange={event => setPassword(event.target.value)}
            autoComplete={isSignUp ? 'new-password' : 'current-password'}
          />
          <Space wrap>
            <Button type="primary" loading={authLoading} onClick={handleSignIn}>
              {isSignUp ? '注册' : '登录'}
            </Button>
            <Button type="link" onClick={() => setIsSignUp(prev => !prev)}>
              {isSignUp ? '已有账号，去登录' : '没有账号，去注册'}
            </Button>
            {!isSignUp && (
              <Button
                type="link"
                onClick={() => {
                  setResetEmail(email.trim());
                  setResetModalOpen(true);
                }}
              >
                忘记密码
              </Button>
            )}
          </Space>
          <Divider style={{ margin: '6px 0 0' }} />
          <Text type="secondary">使用邮箱与密码登录后，可同步管理你的历史工作流记录。</Text>
        </div>
      </Modal>

      <Modal
        title="发送重置密码邮件"
        open={resetModalOpen}
        onCancel={() => setResetModalOpen(false)}
        onOk={() => void handleSendResetEmail()}
        okText="发送邮件"
        confirmLoading={resetLoading}
      >
        <Text type="secondary">请输入注册邮箱，系统会发送密码重置链接。</Text>
        <Input
          style={{ marginTop: 12 }}
          placeholder="邮箱"
          value={resetEmail}
          onChange={event => setResetEmail(event.target.value)}
        />
      </Modal>

      <Modal
        title="修改密码"
        open={changePwdOpen}
        onCancel={() => setChangePwdOpen(false)}
        onOk={() => void handleChangePassword()}
        okText="更新密码"
        confirmLoading={changePwdLoading}
      >
        <Text type="secondary">新密码至少 8 位，更新后下次登录生效。</Text>
        <Input.Password
          style={{ marginTop: 12 }}
          placeholder="新密码"
          value={newPassword}
          onChange={event => setNewPassword(event.target.value)}
          autoComplete="new-password"
        />
        <Input.Password
          style={{ marginTop: 12 }}
          placeholder="确认新密码"
          value={confirmPassword}
          onChange={event => setConfirmPassword(event.target.value)}
          autoComplete="new-password"
        />
      </Modal>
    </Layout>
  );
}

export default HomePage;
