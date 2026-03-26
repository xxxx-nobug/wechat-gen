# WeChat Article Generator - Skill Definitions

## Overview

This document defines the skills for the WeChat Article Generator project. Each skill provides specific functionality for the article generation workflow.

.

## Skills

### 1. `create_outline`
   - Generate article outline from topic/prompt
   - **Inputs**:
     - `topic` (str): Article topic
     - `prompt` (str): Detailed description of the article
     - `title` (str, optional): Article title
     - `target_words` (int, optional): Target word count
     - `lang` (str, optional): Language ('zh' or 'en')
     - `max_iters` (int, optional): Maximum refinement iterations. Default: 3
     - `enable_search` (bool, optional): Enable web search. Default: False
     - `enable_diagram` (bool, optional): Enable diagram generation. Default: True
     - `auto_title` (bool, optional): Auto-generate title. Default: False
     - `interactive` (bool, optional): Interactive mode. Default: False

   - **Outputs**:
     - `outline` (str): Generated article outline
     - `draft` (str): Generated article draft
     - `critique_plan` (str): Critique and refinement plan
     - `refined` (str): Refined article
     - `guided` (str): Guided rewrite
     - `diagrams` (str): Diagram suggestions
     - `final` (str): Final article
     - `final_path` (str): Path to final output

   - **Example**:
   ```python
   outline = create_outline(
       topic="人工智能的未来发展",
       title="AI技术趋势分析",
       target_words=4000,
       lang="zh",
       enable_search=True,
       enable_diagram=True
   )
   ```
