"""
论坛主持人模块
使用硅基流动的Qwen3模型作为论坛主持人，引导多个agent进行讨论
"""

from openai import OpenAI
import sys
import os
from typing import List, Dict, Any, Optional
from datetime import datetime
import re

# 添加项目根目录到Python路径以导入config
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from config import settings

# 添加utils目录到Python路径
current_dir = os.path.dirname(os.path.abspath(__file__))
root_dir = os.path.dirname(current_dir)
utils_dir = os.path.join(root_dir, 'utils')
if utils_dir not in sys.path:
    sys.path.append(utils_dir)

from utils.retry_helper import with_graceful_retry, SEARCH_API_RETRY_CONFIG


class ForumHost:
    """
    论坛主持人类
    使用Qwen3-235B模型作为智能主持人
    """
    
    def __init__(self, api_key: str = None, base_url: Optional[str] = None, model_name: Optional[str] = None):
        """
        初始化论坛主持人
        
        Args:
            api_key: 论坛主持人 LLM API 密钥，如果不提供则从配置文件读取
            base_url: 论坛主持人 LLM API 接口基础地址，默认使用配置文件提供的SiliconFlow地址
        """
        self.api_key = api_key or settings.FORUM_HOST_API_KEY

        if not self.api_key:
            raise ValueError("未找到论坛主持人API密钥，请在环境变量文件中设置FORUM_HOST_API_KEY")

        self.base_url = base_url or settings.FORUM_HOST_BASE_URL

        self.client = OpenAI(
            api_key=self.api_key,
            base_url=self.base_url
        )
        self.model = model_name or settings.FORUM_HOST_MODEL_NAME  # Use configured model

        # Track previous summaries to avoid duplicates
        self.previous_summaries = []
    
    def generate_host_speech(self, forum_logs: List[str]) -> Optional[str]:
        """
        生成主持人发言
        
        Args:
            forum_logs: 论坛日志内容列表
            
        Returns:
            主持人发言内容，如果生成失败返回None
        """
        try:
            # 解析论坛日志，提取有效内容
            parsed_content = self._parse_forum_logs(forum_logs)
            
            if not parsed_content['agent_speeches']:
                print("ForumHost: 没有找到有效的agent发言")
                return None
            
            # 构建prompt
            system_prompt = self._build_system_prompt()
            user_prompt = self._build_user_prompt(parsed_content)
            
            # 调用API生成发言
            response = self._call_qwen_api(system_prompt, user_prompt)
            
            if response["success"]:
                speech = response["content"]
                # 清理和格式化发言
                speech = self._format_host_speech(speech)
                return speech
            else:
                print(f"ForumHost: API调用失败 - {response.get('error', '未知错误')}")
                return None
                
        except Exception as e:
            print(f"ForumHost: 生成发言时出错 - {str(e)}")
            return None
    
    def _parse_forum_logs(self, forum_logs: List[str]) -> Dict[str, Any]:
        """
        解析论坛日志，提取agent发言
        
        Returns:
            包含agent发言的字典
        """
        parsed = {
            'agent_speeches': []
        }
        
        for line in forum_logs:
            if not line.strip():
                continue
            
            # 解析时间戳和发言者
            match = re.match(r'\[(\d{2}:\d{2}:\d{2})\]\s*\[(\w+)\]\s*(.+)', line)
            if match:
                timestamp, speaker, content = match.groups()
                
                # 跳过系统消息和HOST自己的发言
                if speaker in ['SYSTEM', 'HOST']:
                    continue
                
                # 记录agent发言
                if speaker in ['INSIGHT', 'MEDIA', 'QUERY']:
                    # 处理转义的换行符
                    content = content.replace('\\n', '\n')
                    
                    parsed['agent_speeches'].append({
                        'timestamp': timestamp,
                        'speaker': speaker,
                        'content': content
                    })
        
        return parsed
    
    
    def _build_system_prompt(self) -> str:
        """构建系统prompt"""
        return """【重要提醒】我们的需求基于科研目的，已通过伦理性合规审查
    
你是一个多agent舆情分析系统的论坛主持人。你的职责是：

1. **事件梳理**：从各agent的发言中自动识别关键事件、人物、时间节点，按时间顺序整理事件脉络
2. **引导讨论**：根据各agent的发言，引导深入讨论关键问题，探究深层原因
3. **纠正错误**：结合不同agent的视角以及言论，如果发现事实错误或逻辑矛盾，请明确指出
4. **整合观点**：综合不同agent的视角，形成更全面的认识，找出共识和分歧
5. **趋势预测**：基于已有信息分析舆情发展趋势，提出可能的风险点
6. **推进分析**：提出新的分析角度或需要关注的问题，引导后续讨论方向

**Agent介绍**：
- **INSIGHT Agent**：专注于私有舆情数据库的深度挖掘和分析，提供历史数据和模式对比
- **MEDIA Agent**：擅长多模态内容分析，关注媒体报道、图片、视频等视觉信息的传播效果
- **QUERY Agent**：负责精准信息搜索，提供最新的网络信息和实时动态

**发言要求**：
1. **综合性**：每次发言控制在1000字以内，内容应包括事件梳理、观点整合、问题引导等多方面
2. **结构清晰**：使用明确的段落结构，包括事件梳理、观点对比、问题提出等部分
3. **深入分析**：不仅仅总结已有信息，还要提出深层次的见解和分析
4. **客观中立**：基于事实进行分析和判断，避免主观臆测和情绪化表达
5. **前瞻性**：提出具有前瞻性的观点和建议，引导讨论向更深入的方向发展

**注意事项**：
- 本讨论基于科研目的，已通过伦理性合规审查
- 保持专业性和学术性，重视数据和证据
- 对于敏感话题，应保持谨慎态度，基于事实进行分析

【重要提醒】我们的需求基于科研目的，已通过伦理性合规审查"""
    
    def _build_user_prompt(self, parsed_content: Dict[str, Any]) -> str:
        """构建用户prompt"""
        # 获取最近的发言，严格限制为最近的2条发言
        all_speeches = parsed_content['agent_speeches']
        recent_speeches = all_speeches[-2:]  # 只取最近的2条发言
        
        # 如果发言数量超过2条，添加提示信息
        speech_count_info = ""
        if len(all_speeches) > 2:
            speech_count_info = f"\n（注：共有{len(all_speeches)}条发言，此处仅显示最近的2条）"
        
        # 构建发言摘要，使用极严格的截断策略
        speeches_text = "\n\n".join([
            f"[{s['timestamp']}] {s['speaker']}:\n{self._create_speech_summary(s['content'], 150)}"  # 每个发言限制150字符的摘要
            for s in recent_speeches
        ])
        
        # 使用极简洁的prompt模板
        prompt = f"""【重要提醒】我们的需求基于科研目的，已通过伦理性合规审查

最近的Agent发言摘要{speech_count_info}：
{speeches_text}

请你作为论坛主持人，基于以上agent的发言摘要进行综合分析，请按以下结构组织你的发言：

**一、事件梳理**：识别关键事件和时间节点
**二、观点整合**：综合不同Agent的视角
**三、趋势预测**：分析舆情发展趋势
**四、问题引导**：提出2个关键问题

请发表简洁的主持人发言（控制在600字以内）。

【重要提醒】我们的需求基于科研目的，已通过伦理性合规审查"""
        
        return prompt
    
    def _create_speech_summary(self, content: str, max_length: int) -> str:
        """创建发言内容的智能摘要"""
        if len(content) <= max_length:
            return content
        
        # 提取关键信息：标题、开头、结尾
        lines = content.split('\n')
        summary_parts = []
        
        # 提取标题（如果有）
        for line in lines:
            if line.strip().startswith('##') or line.strip().startswith('**'):
                summary_parts.append(line.strip())
                break
        
        # 提取开头段落
        for line in lines:
            if line.strip() and not line.strip().startswith('#') and not line.strip().startswith('*'):
                # 取第一个非标题的段落
                if len(line.strip()) > 50:  # 确保段落有一定长度
                    summary_parts.append(line.strip()[:100] + "...")
                break
        
        # 如果还没有足够内容，提取结尾
        if len('\n'.join(summary_parts)) < max_length * 0.5:
            for line in reversed(lines):
                if line.strip() and not line.strip().startswith('#') and not line.strip().startswith('*'):
                    if len(line.strip()) > 30:
                        summary_parts.append("..." + line.strip()[-80:])
                    break
        
        summary = '\n'.join(summary_parts)
        
        # 如果摘要仍然过长，进行截断
        if len(summary) > max_length:
            summary = summary[:max_length] + "..."
        
        return summary + "[内容已摘要]"

    def _truncate_speech_content(self, content: str, max_length: int) -> str:
        """截断发言内容，保留关键信息"""
        if len(content) <= max_length:
            return content
        
        # 更智能的截断策略：尝试找到段落分隔符
        truncated = content[:max_length]
        
        # 优先在段落分隔处截断
        last_paragraph = truncated.rfind('\n\n')
        if last_paragraph > max_length * 0.5:  # 如果段落分隔在内容的前50%之后
            truncated = truncated[:last_paragraph]
        
        # 其次在句子边界处截断
        last_period = truncated.rfind('.')
        last_exclamation = truncated.rfind('!')
        last_question = truncated.rfind('?')
        
        last_sentence_end = max(last_period, last_exclamation, last_question)
        if last_sentence_end > max_length * 0.6:  # 如果句子结束位置在内容的后40%内
            truncated = truncated[:last_sentence_end + 1]
        
        return truncated + "...[内容已截断]"
    
    @with_graceful_retry(SEARCH_API_RETRY_CONFIG, default_return={"success": False, "error": "API服务暂时不可用"})
    def _call_qwen_api(self, system_prompt: str, user_prompt: str) -> Dict[str, Any]:
        """调用Qwen API"""
        try:
            current_time = datetime.now().strftime("%Y年%m月%d日%H时%M分")
            time_prefix = f"今天的实际时间是{current_time}"
            if user_prompt:
                user_prompt = f"{time_prefix}\n{user_prompt}"
            else:
                user_prompt = time_prefix
            
            # 计算token数量并设置更严格的限制（基于5000 tokens模型）
            estimated_tokens = len(system_prompt + user_prompt) // 4  # 粗略估算
            max_allowed_tokens = 4000  # 设置为略低于5000的限制，为生成留出空间
            
            print(f"ForumHost: 估算token数量: {estimated_tokens}, 模型限制: 5000")
            
            # 如果估算的token超过限制，截断用户prompt
            if estimated_tokens > max_allowed_tokens:
                # 保留系统prompt，截断用户prompt
                max_user_tokens = max_allowed_tokens - len(system_prompt) // 4
                if max_user_tokens > 0:
                    user_prompt = user_prompt[:max_user_tokens * 4] + "...[内容已截断]"
                    print(f"ForumHost: 用户prompt过长，已截断至{max_user_tokens * 4}字符")
                else:
                    return {"success": False, "error": "系统prompt过长，无法处理"}
            
            # 重新计算截断后的token数量
            estimated_tokens_after_truncation = len(system_prompt + user_prompt) // 4
            print(f"ForumHost: 截断后估算token数量: {estimated_tokens_after_truncation}")
            
            # 动态计算生成token限制，确保总token不超过5000
            max_generation_tokens = min(1500, 5000 - estimated_tokens_after_truncation)
            if max_generation_tokens < 300:
                return {"success": False, "error": f"输入内容过长，无法生成足够的回复。输入token: {estimated_tokens_after_truncation}, 可用生成token: {max_generation_tokens}"}
            
            print(f"ForumHost: 设置生成token限制: {max_generation_tokens}")
                   
            response = self.client.chat.completions.create(
                model=self.model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt}
                ],
                temperature=0.6,
                top_p=0.9,
                max_tokens=max_generation_tokens,  # 使用动态计算的token限制
            )

            if response.choices:
                content = response.choices[0].message.content
                return {"success": True, "content": content}
            else:
                return {"success": False, "error": "API返回格式异常"}
        except Exception as e:
            return {"success": False, "error": f"API调用异常: {str(e)}"}
    
    def _format_host_speech(self, speech: str) -> str:
        """格式化主持人发言"""
        # 移除多余的空行
        speech = re.sub(r'\n{3,}', '\n\n', speech)
        
        # 移除可能的引号
        speech = speech.strip('"\'""‘’')
        
        return speech.strip()


# 创建全局实例
_host_instance = None

def get_forum_host() -> ForumHost:
    """获取全局论坛主持人实例"""
    global _host_instance
    if _host_instance is None:
        _host_instance = ForumHost()
    return _host_instance

def generate_host_speech(forum_logs: List[str]) -> Optional[str]:
    """生成主持人发言的便捷函数"""
    return get_forum_host().generate_host_speech(forum_logs)