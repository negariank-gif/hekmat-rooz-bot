# -*- coding: utf-8 -*-
"""
ربات لیبرو — نسخهٔ منبع‌زنده
- شعر: گنجور (کامل، بدون دخل و تصرف)
- مقاله علمی: PubMed (با DOI)
- جستار: Aeon / Psyche (RSS)
- کیس شرکت‌ها: HBR / MIT Sloan (RSS)
- کتاب: Open Library (فقط عنوان و نویسنده، تأییدشده)
- ترجمه: Claude API (فقط ترجمه؛ اگر وفادار نبود، پست نمی‌رود)
قانون: تکراری، ناقص یا بدون منبع = ارسال نمی‌شود.
"""
import os
import re
import sys
import io
import json
import time
import html
import random
import xml.etree.ElementTree as ET
