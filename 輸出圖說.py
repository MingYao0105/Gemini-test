# -*- coding: utf-8 -*-
"""
ETABS to AutoCAD Drawing Automation Script

Description:
This script connects to an open ETABS instance, extracts grid, story, column, and beam data,
and then connects to an open AutoCAD instance to draw the structural plan and frame elevations.

Version: 1.0
Author: Gemini AI
Date: 2025-10-20
"""

import win32com.client
from pyautocad import Autocad, APoint
import math

# --- 全域設定 (可依需求修改) ---
# 圖層名稱設定
LAYER_GRID = "S-GRID"
LAYER_GRID_TEXT = "S-GRID-TEXT"
LAYER_COLUMN = "S-COL"
LAYER_BEAM = "S-BEAM"
LAYER_DIM = "S-DIM"
LAYER_MEMBER_TEXT = "S-MEMBER-TEXT"

# 繪圖比例與樣式設定
TEXT_HEIGHT = 250  # 文字高度 (mm)
GRID_BUBBLE_RADIUS = 500 # 網格線泡泡半徑 (mm)
DRAWING_SCALE_FACTOR = 1.0 # 繪圖比例因子 (ETABS單位直接對應AutoCAD單位)

# --- 1. ETABS API 相關函式 ---

def connect_to_etabs():
    """連接到已開啟的 ETABS 實例"""
    try:
        # 連接ETABS COM物件
        myEtabsObject = win32com.client.Dispatch("CSI.ETABS.API.ETABSObject")
        # 取得 SapModel 物件
        SapModel = myEtabsObject.SapModel
        print("成功連接到 ETABS。")
        return SapModel
    except Exception as e:
        print(f"無法連接到 ETABS，請確認 ETABS 已開啟且模型已載入。錯誤訊息: {e}")
        return None

def get_story_data(SapModel):
    """從 ETABS 取得樓層資訊"""
    stories = {}
    try:
        [number_stories, story_names, story_elevations, _, _, _] = SapModel.Story.GetStories_2()
        for i in range(number_stories):
            stories[story_names[i]] = {'elevation': story_elevations[i] * 1000} # 假設ETABS單位為m，轉為mm
        print("成功取得樓層資料。")
        return stories
    except Exception as e:
        print(f"取得樓層資料失敗: {e}")
        return {}

def get_grid_data(SapModel):
    """從 ETABS 取得網格線資訊"""
    grids = {'X': [], 'Y': []}
    try:
        # 取得X向網格線
        [_, x_ids, x_ordinates, _, _] = SapModel.GridSys.GetGridLines("PRIMARY", 1)
        for i in range(len(x_ids)):
            grids['X'].append({'id': x_ids[i], 'ordinate': x_ordinates[i] * 1000})

        # 取得Y向網格線
        [_, y_ids, y_ordinates, _, _] = SapModel.GridSys.GetGridLines("PRIMARY", 2)
        for i in range(len(y_ids)):
            grids['Y'].append({'id': y_ids[i], 'ordinate': y_ordinates[i] * 1000})
        
        print("成功取得網格資料。")
        return grids
    except Exception as e:
        print(f"取得網格資料失敗: {e}")
        return {}

def get_frame_data(SapModel):
    """從 ETABS 取得所有梁、柱構件資訊"""
    frames = []
    try:
        [ret, number_frames, frame_names, prop_names, _, _, _, _, _, _, _, _] = SapModel.FrameObj.GetAllFrames()
        
        for name in frame_names:
            [_, story, guid, _, _] = SapModel.FrameObj.GetLabelFromName(name)
            [_, point1_name, point2_name] = SapModel.FrameObj.GetPoints(name)
            [x1, y1, z1] = SapModel.PointObj.GetCoordCartesian(point1_name)
            [x2, y2, z2] = SapModel.PointObj.GetCoordCartesian(point2_name)
            [prop_name, _, _] = SapModel.FrameObj.GetSection(name)
            
            # 簡單判斷是梁還是柱 (垂直為柱)
            member_type = "Column" if (abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6) else "Beam"

            frames.append({
                'name': name,
                'story': story,
                'type': member_type,
                'section': prop_name,
                'p1': {'x': x1 * 1000, 'y': y1 * 1000, 'z': z1 * 1000},
                'p2': {'x': x2 * 1000, 'y': y2 * 1000, 'z': z2 * 1000},
            })
        print(f"成功取得 {len(frames)} 個構架資料。")
        return frames
    except Exception as e:
        print(f"取得構架資料失敗: {e}")
        return []

# --- 2. AutoCAD API 相關函式 ---

def connect_to_autocad():
    """連接到已開啟的 AutoCAD 實例"""
    try:
        acad = Autocad(create_if_not_exists=True)
        acad.prompt("已成功透過 Python 連接到 AutoCAD。\n")
        print("成功連接到 AutoCAD。")
        return acad
    except Exception as e:
        print(f"無法連接到 AutoCAD，請確認 AutoCAD 已開啟一個空白圖面。錯誤訊息: {e}")
        return None

def setup_layers(doc):
    """在 AutoCAD 中建立所需圖層"""
    layers_to_create = {
        LAYER_GRID: 1,      # Blue
        LAYER_GRID_TEXT: 2, # Yellow
        LAYER_COLUMN: 3,    # Green
        LAYER_BEAM: 4,      # Cyan
        LAYER_DIM: 5,       # Red
        LAYER_MEMBER_TEXT: 6 # Magenta
    }
    for layer_name, color_index in layers_to_create.items():
        try:
            layer = doc.Layers.Add(layer_name)
            layer.color = color_index
        except:
            # 如果圖層已存在，則忽略錯誤
            pass
    print("圖層設定完成。")

def get_section_dimensions(section_name):
    """
    從斷面名稱解析尺寸 (簡易版，需要根據您的命名規則客製化)
    例如: H400X200X8X13 -> {'H': 400, 'B': 200}
    """
    # 這裡只做最簡單的示範，實際應用需要更穩健的解析邏輯
    try:
        parts = section_name.upper().replace('X', ' ').split()
        if parts[0].startswith('H') and len(parts) >= 3:
            return {'H': float(parts[1]), 'B': float(parts[2])}
        # 可以增加對 RC 柱的解析, e.g., C50X70
        if parts[0].startswith('C') and len(parts) >= 2:
            return {'H': float(parts[1]), 'B': float(parts[0][1:])}
    except:
        pass
    return {'H': 500, 'B': 500} # Default size if parsing fails

# --- 3. 繪圖函式 ---

def draw_plan_view(acad, story_name, story_elevation, grids, frames, origin_point):
    """繪製單一樓層的平面圖"""
    doc = acad.doc
    print(f"開始繪製樓層平面圖: {story_name}")

    # --- 繪製網格線 ---
    doc.ActiveLayer = doc.Layers.Item(LAYER_GRID)
    x_coords = [g['ordinate'] for g in grids['X']]
    y_coords = [g['ordinate'] for g in grids['Y']]
    x_min, x_max = min(x_coords), max(x_coords)
    y_min, y_max = min(y_coords), max(y_coords)
    
    # 繪製X向網格線和泡泡
    for grid in grids['X']:
        p1 = APoint(grid['ordinate'], y_min - 2 * GRID_BUBBLE_RADIUS) + origin_point
        p2 = APoint(grid['ordinate'], y_max + 2 * GRID_BUBBLE_RADIUS) + origin_point
        acad.model.AddLine(p1, p2)
        
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID_TEXT)
        bubble_center = APoint(grid['ordinate'], y_min - 3 * GRID_BUBBLE_RADIUS) + origin_point
        acad.model.AddCircle(bubble_center, GRID_BUBBLE_RADIUS)
        acad.model.AddText(grid['id'], bubble_center, TEXT_HEIGHT).Alignment = 11 # acAlignmentMiddleCenter

    # 繪製Y向網格線和泡泡
    for grid in grids['Y']:
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID)
        p1 = APoint(x_min - 2 * GRID_BUBBLE_RADIUS, grid['ordinate']) + origin_point
        p2 = APoint(x_max + 2 * GRID_BUBBLE_RADIUS, grid['ordinate']) + origin_point
        acad.model.AddLine(p1, p2)
        
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID_TEXT)
        bubble_center = APoint(x_min - 3 * GRID_BUBBLE_RADIUS, grid['ordinate']) + origin_point
        acad.model.AddCircle(bubble_center, GRID_BUBBLE_RADIUS)
        acad.model.AddText(grid['id'], bubble_center, TEXT_HEIGHT).Alignment = 11

    # --- 繪製柱和梁 ---
    story_frames = [f for f in frames if f['story'] == story_name]
    
    # 繪製柱
    doc.ActiveLayer = doc.Layers.Item(LAYER_COLUMN)
    for frame in story_frames:
        if frame['type'] == 'Column':
            p = frame['p1']
            dims = get_section_dimensions(frame['section'])
            w, d = dims['B'], dims['H']
            
            # 繪製矩形代表柱
            p1 = APoint(p['x'] - w/2, p['y'] - d/2) + origin_point
            p2 = APoint(p['x'] + w/2, p['y'] - d/2) + origin_point
            p3 = APoint(p['x'] + w/2, p['y'] + d/2) + origin_point
            p4 = APoint(p['x'] - w/2, p['y'] + d/2) + origin_point
            acad.model.AddLightWeightPolyline([p1.x,p1.y, p2.x,p2.y, p3.x,p3.y, p4.x,p4.y, p1.x,p1.y])

    # 繪製梁
    doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM)
    for frame in story_frames:
        if frame['type'] == 'Beam':
            p1 = APoint(frame['p1']['x'], frame['p1']['y']) + origin_point
            p2 = APoint(frame['p2']['x'], frame['p2']['y']) + origin_point
            acad.model.AddLine(p1, p2)
            
            # 標註梁斷面尺寸
            doc.ActiveLayer = doc.Layers.Item(LAYER_MEMBER_TEXT)
            mid_point = APoint((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
            angle = math.atan2(p2.y - p1.y, p2.x - p1.x)
            text = acad.model.AddText(frame['section'], mid_point, TEXT_HEIGHT)
            text.Rotation = angle

def draw_frame_elevation(acad, grid_id, grid_ordinate, stories, grids, frames, origin_point):
    """繪製單一網格的立面圖"""
    doc = acad.doc
    print(f"開始繪製網格立面圖: {grid_id}")
    
    # --- 繪製樓層線和高程 ---
    doc.ActiveLayer = doc.Layers.Item(LAYER_GRID)
    story_items = sorted(stories.items(), key=lambda item: item[1]['elevation'])
    x_coords = [g['ordinate'] for g in grids['X']]
    x_min, x_max = min(x_coords), max(x_coords)

    for name, data in story_items:
        elev = data['elevation']
        p1 = APoint(x_min - 2 * GRID_BUBBLE_RADIUS, elev) + origin_point
        p2 = APoint(x_max + 2 * GRID_BUBBLE_RADIUS, elev) + origin_point
        acad.model.AddLine(p1, p2)
        
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID_TEXT)
        text_pt = APoint(x_min - 3 * GRID_BUBBLE_RADIUS, elev) + origin_point
        acad.model.AddText(f"{name} (EL. {elev/1000:.2f}m)", text_pt, TEXT_HEIGHT)

    # --- 繪製構件 ---
    # 篩選出在此立面上的構件
    elevation_frames = []
    for f in frames:
        # 假設是Y向的網格線立面，所以要找Y座標接近的構件
        if abs(f['p1']['y'] - grid_ordinate) < 1.0:
            elevation_frames.append(f)
            
    # 繪製柱
    doc.ActiveLayer = doc.Layers.Item(LAYER_COLUMN)
    for frame in elevation_frames:
        if frame['type'] == 'Column':
            p1 = APoint(frame['p1']['x'], frame['p1']['z']) + origin_point
            p2 = APoint(frame['p2']['x'], frame['p2']['z']) + origin_point
            acad.model.AddLine(p1, p2) # 簡化為線條

    # 繪製梁
    doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM)
    for frame in elevation_frames:
        if frame['type'] == 'Beam':
            p1 = APoint(frame['p1']['x'], frame['p1']['z']) + origin_point
            p2 = APoint(frame['p2']['x'], frame['p2']['z']) + origin_point
            acad.model.AddLine(p1, p2)


# --- 4. 主程式執行區塊 ---

if __name__ == "__main__":
    print("--- 開始執行 ETABS to AutoCAD 自動繪圖腳本 ---")
    
    # 步驟 1: 連接到 ETABS 和 AutoCAD
    SapModel = connect_to_etabs()
    acad = connect_to_autocad()
    
    if SapModel is None or acad is None:
        print("連線失敗，程式終止。")
    else:
        # 步驟 2: 設定 AutoCAD 環境
        doc = acad.doc
        setup_layers(doc)
        
        # 步驟 3: 從 ETABS 擷取資料
        # 注意：ETABS單位應設為 N, m, C，腳本內部會轉為 mm
        SapModel.SetPresentUnits(6) # 6 = N, m, C
        
        stories = get_story_data(SapModel)
        grids = get_grid_data(SapModel)
        frames = get_frame_data(SapModel)

        # 步驟 4: 執行繪圖
        if stories and grids and frames:
            
            # --- 繪製平面圖 ---
            # 選擇要繪製的樓層 (例如：RF)
            target_story = "RF"
            if target_story in stories:
                plan_origin = APoint(0, 0)
                draw_plan_view(acad, target_story, stories[target_story]['elevation'], grids, frames, plan_origin)
            else:
                print(f"找不到樓層 {target_story}，無法繪製平面圖。")

            # --- 繪製立面圖 ---
            # 選擇要繪製的網格線 (例如：網格 '2')
            target_grid_id = '2'
            target_grid = next((g for g in grids['Y'] if g['id'] == target_grid_id), None)
            
            if target_grid:
                # 將立面圖畫在平面圖右側
                elevation_origin = APoint(max(g['ordinate'] for g in grids['X']) + 15000, 0)
                draw_frame_elevation(acad, target_grid_id, target_grid['ordinate'], stories, grids, frames, elevation_origin)
            else:
                print(f"找不到網格 {target_grid_id}，無法繪製立面圖。")

            acad.app.ZoomExtents()
            print("--- 所有繪圖任務完成 ---")
        else:
            print("資料擷取不完整，無法進行繪圖。")