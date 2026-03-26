"""
Tavily Search API Client
专为AI代理设计的搜索API，支持文本和图片搜索
官网: https://tavily.com/
免费额度: 每月1000次搜索
"""

from __future__ import annotations

import json
import os
from typing import Any, Dict, List, Optional

import requests


TAVILY_API_URL = "https://api.tavily.com/search"


class TavilySearchClient:
    def __init__(self, api_key: Optional[str] = None) -> None:
        self.api_key = api_key or os.getenv("TAVILY_API_KEY")
        if not self.api_key:
            raise ValueError("TAVILY_API_KEY is required. Get it from https://tavily.com/")

    @classmethod
    def from_env(cls) -> "TavilySearchClient":
        return cls()

    def search(
        self,
        query: str,
        limit: int = 5,
        include_images: bool = False,
        include_answer: bool = False,
        include_raw_content: bool = False,
    ) -> List[Dict[str, Any]]:
        """
        执行搜索

        Args:
            query: 搜索关键词
            limit: 返回结果数量
            include_images: 是否包含图片结果
            include_answer: 是否包含AI摘要答案
            include_raw_content: 是否包含原始内容

        Returns:
            搜索结果列表
        """
        headers = {
            "Content-Type": "application/json",
        }

        payload = {
            "api_key": self.api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": limit,
            "include_images": include_images,
            "include_answer": include_answer,
            "include_raw_content": include_raw_content,
        }

        try:
            response = requests.post(TAVILY_API_URL, json=payload, headers=headers, timeout=30)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Tavily search failed: {e}")

        return self._parse_results(data)

    def search_with_images(
        self,
        query: str,
        limit: int = 5,
    ) -> Dict[str, Any]:
        """
        执行搜索并返回文本结果和图片

        Returns:
            包含 'results' 和 'images' 的字典
        """
        headers = {
            "Content-Type": "application/json",
        }

        payload = {
            "api_key": self.api_key,
            "query": query,
            "search_depth": "basic",
            "max_results": limit,
            "include_images": True,
            "include_answer": True,
            "include_raw_content": False,
        }

        try:
            response = requests.post(TAVILY_API_URL, json=payload, headers=headers, timeout=30)
            response.raise_for_status()
            data = response.json()
        except requests.exceptions.RequestException as e:
            raise RuntimeError(f"Tavily search failed: {e}")

        results = self._parse_results(data)
        images = data.get("images", [])

        return {
            "results": results,
            "images": images,
        }

    def _parse_results(self, data: Dict[str, Any]) -> List[Dict[str, Any]]:
        results = data.get("results", [])
        parsed = []

        for item in results:
            parsed.append({
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "content": item.get("content", ""),
                "score": item.get("score", 0),
            })

        return parsed

    def search_with_fallback(
        self,
        query: str,
        limit: int = 5,
    ) -> List[Dict[str, Any]]:
        """带降级处理的搜索"""
        try:
            return self.search(query, limit=limit)
        except Exception as e:
            print(f"Tavily search error: {e}")
            return []


def get_tavily_search_tool() -> Dict[str, Any]:
    """返回Tavily搜索工具定义"""
    return {
        "type": "function",
        "function": {
            "name": "tavily_search",
            "description": (
                "Search the web using Tavily AI search engine. "
                "Supports text and image results. Best for AI agents needing up-to-date information."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "description": "Search query"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5, "description": "Max results"},
                    "include_images": {"type": "boolean", "default": False, "description": "Include image results"},
                },
                "required": ["query"],
            },
        },
    }


def get_image_search_tool() -> Dict[str, Any]:
    """返回图片搜索工具定义"""
    return {
        "type": "function",
        "function": {
            "name": "image_search",
            "description": (
                "Search for images on the web. "
                "Returns image URLs that can be used in articles."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "minLength": 1, "description": "Image search query"},
                    "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5, "description": "Max images"},
                },
                "required": ["query"],
            },
        },
    }
