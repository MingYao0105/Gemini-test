# -*- coding: utf-8 -*-
"""
ETABS to AutoCAD Drawing Automation Script (v2.4 Auto-Select Single Grid)

Description:
This script connects to an open ETABS instance. If only one grid system exists,
it is selected automatically. Otherwise, it prompts the user to select one.
It then extracts data, converts units, and draws plans/elevations in AutoCAD.

The style of key data extraction functions simulates VBA/C# patterns.

Version: 2.4
Author: Gemini AI
Date: 2025-10-20
"""

import clr
from pyautocad import Autocad, APoint
import array
import math
import sys

# --- 全域設定 ---
ETABS_API_PATH = r'C:\Program Files\Computers and Structures\ETABS 21\ETABSv1.dll'

# 圖層與樣式設定
LAYER_GRID = "S-GRID"
LAYER_GRID_TEXT = "S-GRID-TEXT"
LAYER_COLUMN = "S-COL"
LAYER_BEAM = "S-BEAM"
LAYER_DIM = "S-DIM"
LAYER_MEMBER_TEXT = "S-MEMBER-TEXT"
LAYER_BEAM_TEXT = "S-BEAM-TEXT"
LAYER_COLUMN_TEXT = "S-COL-TEXT"
TEXT_HEIGHT = 600
GRID_BUBBLE_RADIUS = 2000
DRAWING_SPACING_BUFFER = 10000 # 圖框之間的間距 (mm)

# --- 1. ETABS API 相關函式 ---

def get_all_grid_system_names(SapModel):
    try:
        number_grids = 0
        grid_names = []
        api_results = SapModel.GridSys.GetNameList(number_grids, grid_names)
        number_grids = api_results[1]
        grid_names = api_results[2]
        if number_grids > 0:
            print(f"在模型中找到 {number_grids} 個格線系統。")
            return grid_names
        else:
            print("錯誤：模型中未找到任何格線系統。")
            return []
    except Exception as e:
        print(f"取得格線系統列表失敗: {e}")
        return []

def get_story_data(SapModel):
    """從 ETABS 取得樓層資訊。單位為 m。"""
    stories = {}
    try:
        number_stories = 0
        story_names = []
        story_elevations = []
        story_heights = []
        is_master_story = []
        similar_to_story = []
        splice_above = []
        splice_height = []
        api_results = SapModel.Story.GetStories(number_stories, story_names, story_elevations, story_heights, is_master_story, similar_to_story, splice_above, splice_height)
        ret = api_results[0]
        number_stories = api_results[1]+1
        story_names = api_results[2]
        story_elevations = api_results[3]
        for i in range(number_stories):
            stories[story_names[i]] = {'elevation': story_elevations[i]}
        print("成功取得樓層資料。")
        return stories
    except Exception as e:
        print(f"取得樓層資料失敗: {e}")
        return {}

def get_grid_data(SapModel, grid_system_name):
    """從 ETABS 取得指定格線系統的網格線資訊 (使用 GetGridSysCartesian)。單位為 m。"""
    grids = {'X': [], 'Y': []}
    print(f"正在從格線系統 '{grid_system_name}' 讀取資料...")
    try:
        Xo, Yo, RZ, StoryRangeIsDefault, TopStory, BottomStory = 0.0, 0.0, 0.0, False, "", ""
        BubbleSize, GridColor = 0.0, 0
        NumXLines, GridLineIDX, OrdinateX, VisibleX, BubbleLocX = 0, [], [], [], []
        NumYLines, GridLineIDY, OrdinateY, VisibleY, BubbleLocY = 0, [], [], [], []
        NumGenLines, GridLineIDGen, GenOrdX1, GenOrdY1, GenOrdX2, GenOrdY2 = 0, [], [], [], [], []
        VisibleGen, BubbleLocGen = [], []

        api_results = SapModel.GridSys.GetGridSysCartesian(grid_system_name, Xo, Yo, RZ, StoryRangeIsDefault, TopStory, BottomStory, BubbleSize, GridColor, NumXLines, GridLineIDX, OrdinateX, VisibleX, 
                                                           BubbleLocX, NumYLines, GridLineIDY, OrdinateY, VisibleY, BubbleLocY, NumGenLines, GridLineIDGen, GenOrdX1, GenOrdY1, GenOrdX2, GenOrdY2, 
                                                           VisibleGen, BubbleLocGen)
        ret = api_results[0]
        if ret != 0:
            print(f"錯誤：無法取得格線系統 '{grid_system_name}' 的資料，錯誤碼: {ret}")
            return {}

        NumXLines, GridLineIDX, OrdinateX = api_results[9], list(api_results[10]), list(api_results[11])
        NumYLines, GridLineIDY, OrdinateY = api_results[14], list(api_results[15]), list(api_results[16])

        for i in range(NumXLines): grids['X'].append({'id': GridLineIDX[i], 'ordinate': OrdinateX[i]})
        for i in range(NumYLines): grids['Y'].append({'id': GridLineIDY[i], 'ordinate': OrdinateY[i]})
        print("成功取得網格資料。")
        return grids

    except Exception as e:
        print(f"取得網格資料時發生嚴重錯誤: {e}")
        return {}

def get_all_frame_properties_dict(SapModel):
    """使用 GetAllFrameProperties 取得所有斷面名稱與其類型。"""
    frame_properties = {}
    print("正在擷取所有框架斷面屬性...")
    try:
        NumberNames = 0
        PropName, PropType = [], []
        
        api_results = SapModel.PropFrame.GetAllFrameProperties()
        
        ret, NumberNames, PropName, PropType = api_results[0], api_results[1], list(api_results[2]), list(api_results[3])
        
        if ret != 0:
            print(f"GetAllFrameProperties 失敗，錯誤碼: {ret}"); return {}

        for i in range(NumberNames):
            frame_properties[PropName[i]] = PropType[i]
            
        print(f"成功擷取 {NumberNames} 個框架斷面屬性。")
        return frame_properties
    except Exception as e:
        print(f"取得框架斷面屬性失敗: {e}")
        return {}

def get_frame_data(SapModel, frame_props_dict):
    """從 ETABS 取得所有梁、柱構件資訊。單位為 m。"""
    frames = []
    try:
        number_names = 0
        frame_names = [""]
        prop_name_list = [""]
        story_name = [""]
        point_name1 = [""]
        point_name2 = [""]
        point1_x = [0.0]
        point1_y = [0.0]
        point1_z = [0.0]
        point2_x = [0.0]
        point2_y = [0.0]
        point2_z = [0.0]
        angle = [0.0]
        offset1_x = [0.0]
        offset2_x = [0.0]
        offset1_y = [0.0]
        offset2_y = [0.0]
        offset1_z = [0.0]
        offset2_z = [0.0]
        cardinal_point = [0]
        csys="Global"
        api_results = SapModel.FrameObj.GetAllFrames(number_names, frame_names, prop_name_list, story_name, point_name1, point_name2, point1_x, point1_y, point1_z, point2_x, point2_y, point2_z, angle, offset1_x, offset2_x, 
                                                     offset1_y, offset2_y, offset1_z, offset2_z, cardinal_point, csys)
        ret = api_results[0]
        number_names = api_results[1]   
        frame_names = api_results[2]
        prop_name_list = api_results[3]
        story_name = api_results[4]
        point1_x = api_results[7]
        point1_y = api_results[8]
        point1_z = api_results[9]
        point2_x = api_results[10]
        point2_y = api_results[11]
        point2_z = api_results[12]

        if ret != 0:
            print(f"GetAllFrames 失敗，錯誤碼: {ret}")
            return []

        for i in range(number_names):
            x1, y1, z1 = point1_x[i], point1_y[i], point1_z[i]
            x2, y2, z2 = point2_x[i], point2_y[i], point2_z[i]
            section_name = prop_name_list[i]
            
            section_type = frame_props_dict.get(section_name, "Unknown Type")
            
            member_type = "Column" if (abs(x1 - x2) < 1e-6 and abs(y1 - y2) < 1e-6) else "Beam"
            
            frames.append({
                'name': frame_names[i],
                'story': story_name[i],
                'type': member_type,
                'section': section_name,
                'proptype': section_type,
                'p1': {'x': x1, 'y': y1, 'z': z1},
                'p2': {'x': x2, 'y': y2, 'z': z2},
            })
            
        print(f"成功取得 {len(frames)} 個構架資料。")
        return frames
    except Exception as e:
        print(f"取得構架資料失敗: {e}")
        return []

# --- 2. 使用者互動、單位轉換 ---

def prompt_for_drawing_selection(prompt_text, options_list):
    """顯示選項列表，並在最前方加入 [ 全部輸出 ] 選項。"""
    if not options_list: return None
    
    display_options = ["[ 全部輸出 ]"] + options_list
    
    print(f"\n+--- {prompt_text} ---+")
    for i, name in enumerate(display_options):
        print(f"  [{i + 1}] {name}")
    
    while True:
        try:
            choice_index = int(input(f"\n請輸入選項編號 (1-{len(display_options)}): ")) - 1
            if 0 <= choice_index < len(display_options):
                if choice_index == 0:
                    print("您已選擇: [ 全部輸出 ]")
                    return "ALL"
                else:
                    selected = display_options[choice_index]
                    print(f"您已選擇: '{selected}'")
                    return selected
            else:
                print("輸入無效。")
        except:
            print("\n操作已取消或輸入錯誤。")
            return None

def convert_etabs_data_for_drawing(stories, grids, frames):
    """將從 ETABS 讀取的資料 (單位: m) 轉換為繪圖單位 (mm)"""
    for story_name in stories: stories[story_name]['elevation'] *= 1000
    for direction in ['X', 'Y']:
        for grid in grids[direction]: grid['ordinate'] *= 1000
    for frame in frames:
        for point in ['p1', 'p2']:
            for coord in ['x', 'y', 'z']: frame[point][coord] *= 1000
    print("已將所有座標和高程資料從 m 轉換為 mm 以便繪圖。")
    return stories, grids, frames

# --- 3. AutoCAD API 相關函式 ---

def connect_to_autocad():
    """連接到已開啟的 AutoCAD 實例"""
    try:
        acad = Autocad(create_if_not_exists=True)
        acad.prompt("已成功透過 Python 連接到 AutoCAD。\n")
        print("成功連接到 AutoCAD。")
        return acad
    except Exception as e:
        print(f"無法連接到 AutoCAD，請確認 AutoCAD 已開啟。錯誤訊息: {e}")
        return None

def setup_layers(doc):
    """在 AutoCAD 中建立所需圖層"""
    layers = {LAYER_GRID: 1, LAYER_GRID_TEXT: 2, LAYER_COLUMN: 3, 
              LAYER_BEAM: 4, LAYER_DIM: 5, LAYER_MEMBER_TEXT: 6, 
              LAYER_BEAM_TEXT: 2, LAYER_COLUMN_TEXT: 6}
    for name, color in layers.items():
        try:
            layer = doc.Layers.Add(name)
            layer.color = color
        except: pass
    print("圖層設定完成。")

def get_section_dimensions(section_name):
    try:
        parts = section_name.upper().replace('X', ' ').split()
        if parts[0].startswith('H') and len(parts) >= 3: return {'H': float(parts[1]), 'B': float(parts[2])}
        if parts[0].startswith('C') and len(parts) >= 2: return {'H': float(parts[1]), 'B': float(parts[0][1:])}
    except: pass
    return {'H': 500, 'B': 500} # 預設尺寸

# --- 4. 繪圖函式 ---

def draw_plan_view(acad, story_name, grids, frames, origin_point):
    """繪製單一樓層的平面圖 (使用 mm 單位)"""
    doc = acad.doc
    print(f"開始繪製樓層平面圖: {story_name}")
    x_coords = [g['ordinate'] for g in grids['X']]; y_coords = [g['ordinate'] for g in grids['Y']]
    x_min, x_max = min(x_coords), max(x_coords); y_min, y_max = min(y_coords), max(y_coords)
    
    # 繪製網格線和泡泡
    for grid in grids['X']:
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID)
        p1=APoint(grid['ordinate'], y_min - 2*GRID_BUBBLE_RADIUS)+origin_point; p2=APoint(grid['ordinate'], y_max + 2*GRID_BUBBLE_RADIUS)+origin_point
        acad.model.AddLine(p1, p2)
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID_TEXT)
        bubble_center = APoint(grid['ordinate'], y_min - 3 * GRID_BUBBLE_RADIUS) + origin_point
        acad.model.AddCircle(bubble_center, GRID_BUBBLE_RADIUS)
        text = acad.model.AddText(grid['id'], bubble_center, TEXT_HEIGHT)
        text.Alignment = 11 # acAlignmentMiddleCenter
        text.TextAlignmentPoint = bubble_center

    for grid in grids['Y']:
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID)
        p1=APoint(x_min - 2*GRID_BUBBLE_RADIUS, grid['ordinate'])+origin_point; p2=APoint(x_max + 2*GRID_BUBBLE_RADIUS, grid['ordinate'])+origin_point
        acad.model.AddLine(p1, p2)
        doc.ActiveLayer = doc.Layers.Item(LAYER_GRID_TEXT)
        bubble_center = APoint(x_min - 3*GRID_BUBBLE_RADIUS, grid['ordinate']) + origin_point
        acad.model.AddCircle(bubble_center, GRID_BUBBLE_RADIUS)
        text = acad.model.AddText(grid['id'], bubble_center, TEXT_HEIGHT)
        text.Alignment = 11 # acAlignmentMiddleCenter
        text.TextAlignmentPoint = bubble_center

    # 繪製柱和梁
    story_frames = [f for f in frames if f['story'] == story_name]
    for frame in story_frames:
        if frame['type'] == 'Column':
            doc.ActiveLayer = doc.Layers.Item(LAYER_COLUMN)
            p = frame['p1']
            dims = get_section_dimensions(frame['section'])
            w, d = dims['B'], dims['H']
            p1=APoint(p['x']-w/2, p['y']-d/2)+origin_point
            p2=APoint(p['x']+w/2, p['y']-d/2)+origin_point
            p3=APoint(p['x']+w/2, p['y']+d/2)+origin_point
            p4=APoint(p['x']-w/2, p['y']+d/2)+origin_point
            pline_points = [p1.x, p1.y, p2.x, p2.y, p3.x, p3.y, p4.x, p4.y, p1.x, p1.y]
            acad.model.AddLightWeightPolyline(array.array('d', pline_points))
        elif frame['type'] == 'Beam':
            doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM)
            p1 = APoint(frame['p1']['x'], frame['p1']['y']) + origin_point
            p2 = APoint(frame['p2']['x'], frame['p2']['y']) + origin_point
            acad.model.AddLine(p1, p2)
            doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM_TEXT)
            mid_pt = APoint((p1.x+p2.x)/2, (p1.y+p2.y)/2)
            angle = math.atan2(p2.y-p1.y, p2.x-p1.x)
            text = acad.model.AddText(frame['section'], mid_pt, TEXT_HEIGHT); text.Rotation = angle
            text.Alignment = 4 # acAlignmentMiddleCenter
            text.TextAlignmentPoint = mid_pt

def draw_frame_elevation(acad, grid_id, grid_ordinate_mm, stories, grids, frames, origin_point):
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
        text = acad.model.AddText(f"{name} (EL. {elev/1000:.2f}m)", text_pt, TEXT_HEIGHT)
        text.Alignment = 7

    # --- 繪製構件 ---
    elevation_frames = []
    for f in frames:
        if abs(f['p1']['y'] - grid_ordinate_mm) < 1.0 or abs(f['p2']['y'] - grid_ordinate_mm) < 1.0:
            elevation_frames.append(f)
            
    for frame in elevation_frames:
        p1 = APoint(frame['p1']['x'], frame['p1']['z']) + origin_point
        p2 = APoint(frame['p2']['x'], frame['p2']['z']) + origin_point
        
        if frame['type'] == 'Column':
            doc.ActiveLayer = doc.Layers.Item(LAYER_COLUMN)
            acad.model.AddLine(p1, p2)
            
            doc.ActiveLayer = doc.Layers.Item(LAYER_COLUMN_TEXT)
            mid_pt = APoint((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
            text = acad.model.AddText(frame['section'], mid_pt, TEXT_HEIGHT)
            text.Rotation = math.pi / 2
            text.Alignment = 4
            text.TextAlignmentPoint = mid_pt
            
        elif frame['type'] == 'Beam':
            doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM)
            acad.model.AddLine(p1, p2)
            
            doc.ActiveLayer = doc.Layers.Item(LAYER_BEAM_TEXT)
            mid_pt = APoint((p1.x + p2.x) / 2, (p1.y + p2.y) / 2)
            text = acad.model.AddText(frame['section'], mid_pt, TEXT_HEIGHT)
            text.Alignment = 4
            text.TextAlignmentPoint = mid_pt

# --- 5. 主程式執行區塊 ---

if __name__ == "__main__":
    print("--- 開始執行 ETABS to AutoCAD 自動繪圖腳本 ---")
    
    SapModel = None
    try:
        clr.AddReference(ETABS_API_PATH)
        from ETABSv1 import *
    except Exception as e:
        print(f"錯誤：無法載入 ETABS API DLL。請檢查路徑 '{ETABS_API_PATH}' 是否正確。")
        sys.exit()

    try:
        helper = cHelper(Helper())
        myETABSObject = cOAPI(helper.GetObject("CSI.ETABS.API.ETABSObject"))
        SapModel = cSapModel(myETABSObject.SapModel)
        print("成功連接到 ETABS 實例。")
    except Exception as e:
        print(f"錯誤：找不到正在運行的 ETABS 實例，請確認 ETABS 已開啟且載入模型。")
        sys.exit()

    acad = connect_to_autocad()
    
    if SapModel is None or acad is None:
        print("連線失敗，程式終止。")
        sys.exit()

    try:
        doc = acad.app.Documents.Add()
        print("已成功建立新的 AutoCAD 圖檔。")
    except Exception as e:
        print(f"錯誤：無法建立新的 AutoCAD 圖檔。 {e}"); sys.exit()

    setup_layers(doc)
        
    target_units = eUnits.Ton_m_C
    ret = SapModel.SetPresentUnits(target_units)
    if ret == 0: print(f"成功將 ETABS 模型單位設定為: {target_units.ToString()} (Ton, m, C)")
    else: print(f"警告：設定 ETABS 單位失敗，錯誤碼: {ret}")

    frame_properties = get_all_frame_properties_dict(SapModel)
    all_grid_names = get_all_grid_system_names(SapModel)
    chosen_grid_system = None  # 先初始化為 None
    if len(all_grid_names) == 1:
        chosen_grid_system = all_grid_names[0]
        print(f"\n模型中僅找到一個格線系統: '{chosen_grid_system}'，已自動選取。")
    elif len(all_grid_names) > 1:
        chosen_grid_system = prompt_for_drawing_selection("請選擇要匯出圖說的格線系統", all_grid_names)
        # 如果長度為 0，chosen_grid_system 將保持為 None
    if not chosen_grid_system or chosen_grid_system == "ALL": 
        if chosen_grid_system == "ALL": print("錯誤：格線系統選擇不支持 '全部輸出'，請選擇一個。")
        print("未選擇或找不到有效的格線系統，程式終止。"); sys.exit()

    stories_m = get_story_data(SapModel)
    grids_m = get_grid_data(SapModel, chosen_grid_system)
    frames_m = get_frame_data(SapModel, frame_properties)

    if not all([stories_m, grids_m, frames_m]):
        print("資料擷取不完整，無法進行繪圖。程式終止。")
        sys.exit()

    stories_mm, grids_mm, frames_mm = convert_etabs_data_for_drawing(stories_m, grids_m, frames_m)
    # 測試一下新資料: 隨機印出前5個桿件的斷面類型
    print("\n--- 斷面類型擷取測試 ---")
    for i, frame in enumerate(frames_mm[:5]):
        print(f"桿件 {frame['name']} 的斷面 '{frame['section']}' 類型為: {frame['proptype']}")
    
    # --- 繪圖 ---
    print("\n--- 開始執行繪圖任務 ---")
        
    sorted_story_names = sorted(stories_mm.keys(), key=lambda k: stories_mm[k]['elevation'], reverse=True)
    plan_choice = prompt_for_drawing_selection("請選擇要繪製的樓層平面圖", sorted_story_names)    

    current_offset_x = 0
    if plan_choice:
        stories_to_draw = sorted_story_names if plan_choice == "ALL" else [plan_choice]
        x_ordinates = [g['ordinate'] for g in grids_mm['X']]
        drawing_width = max(x_ordinates) - min(x_ordinates)
        
        for story_name in stories_to_draw:
            origin_point = APoint(current_offset_x, 0)
            draw_plan_view(acad, story_name, grids_mm, frames_mm, origin_point)
            current_offset_x += drawing_width + DRAWING_SPACING_BUFFER

    # --- 繪製立面圖 ---
    if grids_mm.get('Y'):
        y_grid_ids = [g['id'] for g in grids_mm['Y']]
        elevation_choice = prompt_for_drawing_selection("請選擇要繪製的 Y 向格線立面圖", y_grid_ids)
        
        current_offset_y = -max(g['ordinate'] for g in grids_mm['Y']) * 1.5
        current_offset_x = 0

        if elevation_choice:
            grids_to_draw = y_grid_ids if elevation_choice == "ALL" else [elevation_choice]
            x_ordinates = [g['ordinate'] for g in grids_mm['X']]
            drawing_width = max(x_ordinates) - min(x_ordinates)

            for grid_id in grids_to_draw:
                target_grid = next((g for g in grids_mm['Y'] if g['id'] == grid_id), None)
                if target_grid:
                    origin_point = APoint(current_offset_x, current_offset_y)
                    draw_frame_elevation(acad, grid_id, target_grid['ordinate'], stories_mm, grids_mm, frames_mm, origin_point)
                    current_offset_x += drawing_width + DRAWING_SPACING_BUFFER
                    
    acad.app.ZoomExtents()
    print("\n--- 所有繪圖任務完成 ---")