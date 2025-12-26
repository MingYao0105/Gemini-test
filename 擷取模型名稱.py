# -*- coding: utf-8 -*-
"""
Steel Beam Connection Design Data Extraction Script

Description:
This script connects to an active ETABS instance to extract data required for
steel beam connection design. It classifies beams into Girders (connecting to columns)
and Beams (beam-to-beam), finds the maximum design shear force for each member from
all steel design combinations, and exports the data to a CSV file.
"""

import clr
import sys
import math
import csv
import os

# --- 全域設定 ---
ETABS_API_PATH = r'C:\Program Files\Computers and Structures\ETABS 21\ETABSv1.dll'
OUTPUT_CSV_FILE = 'beam_connection_design_data.csv'
COORDINATE_TOLERANCE = 1e-6 # 座標比對的容許誤差值

# ==============================================================================
# 步驟 1: 連接 ETABS API 的相關函式
# ==============================================================================

def connect_to_etabs():
    try:
        clr.AddReference(ETABS_API_PATH)
        import ETABSv1
        print("成功載入 ETABS API。")
    except Exception as e:
        print(f"錯誤：無法載入 ETABS API。請檢查：")
        print(f"1. 是否已安裝 'pythonnet' 函式庫 (pip install pythonnet)。")
        print(f"2. ETABS_API_PATH 路徑 '{ETABS_API_PATH}' 是否正確。")
        print(f"詳細錯誤訊息: {e}")
        return None, None

    try:
        helper = ETABSv1.cHelper(ETABSv1.Helper())
        myETABSObject = helper.GetObject("CSI.ETABS.API.ETABSObject")
        SapModel = myETABSObject.SapModel
        print(f"成功連接到 ETABS: {SapModel.GetModelFilename()}")
        return SapModel, ETABSv1
    except Exception as e:
        print(f"錯誤：找不到正在運行的 ETABS，或附加時發生錯誤。")
        print(f"請確認 ETABS 程式已開啟且已載入模型。")
        print(f"詳細錯誤訊息: {e}")
        return None, None

# ==============================================================================
# 步驟 2: 擷取梁桿件資訊的核心函式
# ==============================================================================

def get_beam_data_for_connections(SapModel, ETABSv1):
    """
    擷取所有鋼梁的設計所需資訊。
    """
    print("\n--- 開始擷取鋼梁設計資料 ---")
    
    # # --- 前置作業: 取得所有設計組合名稱 ---
    # try:
    #     num_combos=0
    #     combo_names=[""]
    #     [ret, num_combos, combo_names] = SapModel.RespCombo.GetNameList(num_combos, combo_names)
    #     if ret != 0 or num_combos == 0:
    #         print("警告：模型中找不到任何設計組合，無法取得設計剪力。")
    #         combo_names = []
    # except Exception as e:
    #     print(f"取得設計組合時發生錯誤: {e}"); combo_names = []

    # --- 前置作業: 建立所有柱的節點座標集合，用於快速查找 ---
    column_node_coords = set()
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
        # number_names = api_results[1]   
        frame_names = api_results[2]
        # prop_name_list = api_results[3]
        # story_name = api_results[4]
        point1_x = api_results[7]
        point1_y = api_results[8]
        point1_z = api_results[9]
        point2_x = api_results[10]
        point2_y = api_results[11]
        point2_z = api_results[12]

        for i in range(len(frame_names)):
            # 判斷是否為柱 (垂直桿件)
            if abs(point1_x[i] - point2_x[i]) < COORDINATE_TOLERANCE and abs(point1_y[i] - point2_y[i]) < COORDINATE_TOLERANCE:
                # 將柱的起點和終點座標 (四捨五入到小數點後3位) 加入集合中
                column_node_coords.add((round(point1_x[i], 3), round(point1_y[i], 3)))
                column_node_coords.add((round(point2_x[i], 3), round(point2_y[i], 3)))
        print(f"已識別出 {len(column_node_coords)} 個柱節點位置。")
    except Exception as e:
        print(f"識別柱位置時發生錯誤: {e}"); return []

    all_beams_data = []
    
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

    print(f"正在處理 {number_names} 個框架桿件...")
    for i in range(number_names):
        # --- 判斷是否為梁 (非垂直桿件) ---
        is_beam = not (abs(point1_x[i] - point2_x[i]) < COORDINATE_TOLERANCE and abs(point1_y[i] - point2_y[i]) < COORDINATE_TOLERANCE)
        
        if is_beam:
            unique_name = frame_names[i]
            section_name = prop_name_list[i]
            story_name = story_name[i]
            material_name = ""
            
            # 1. 取得材質 (Material)
            api_results = SapModel.PropFrame.GetMaterial(section_name, material_name)
            ret = api_results[0]
            section_name = api_results[1]
            material_name = api_results[2]

            # 2. 計算梁長
            length = math.sqrt((point2_x[i]-point1_x[i])**2 + (point2_y[i]-point1_y[i])**2 + (point2_z[i]-point1_z[i])**2)
            
            # 3. 取得End Release
            ii, jj = [False], [False]
            StartValue, EndValue = [0.0], [0.0]

            api_results = SapModel.FrameObj.GetReleases(unique_name, ii, jj, StartValue, EndValue)
            ret = api_results[0]
            ii = api_results[1]
            jj = api_results[2]

            releases_str = f"I={ 'Pinned' if ii[2] else 'Fixed' }, J={ 'Pinned' if jj[2] else 'Fixed' }" # M33
            
            # 4. 判斷為大梁或小梁
            p1_on_column = (round(point1_x[i], 3), round(point1_y[i], 3)) in column_node_coords
            p2_on_column = (round(point2_x[i], 3), round(point2_y[i], 3)) in column_node_coords
            beam_type = "Girder" if (p1_on_column or p2_on_column) else "Beam"

            # 5. 取得最大設計剪力 (Max Design Shear)
            max_shear = 0.0
            # if combo_names: # 僅在有設計組合時執行
                # 為此梁的所有設計組合結果請求設計摘要
            number_results = 0
            FrameName = [""], Ratio = [0.0], RatioType = [0], Location = [0.0], ComboName = [""], ErrorSummary = [""], WarningSummary = [""]
            ItemType = eItemType.Objects

            api_results = SapModel.DesignSteel.GetSummaryResults(unique_name, number_results, FrameName, Ratio, RatioType, Location, design_combos, ErrorSummary, WarningSummary, ItemType)
            ret = api_results[0]
            if ret == 0:
                number_results = api_results[1]
                design_combos = api_results[7]
                design_v_major = list(ret[9]) # V major
                    
                if number_results > 0:
                    max_shear = max(abs(v) for v in design_v_major)
            else:
                print(f"警告：無法取得桿件 {unique_name} 的設計結果。請確認已執行鋼構設計。")
            
            # 將所有資料存入字典
            all_beams_data.append({
                "UniqueName": unique_name,
                "Story": story_name,
                "Section": section_name,
                "Material": material_name,
                "Length(m)": round(length, 3),
                "BeamType": beam_type,
                "EndReleases": releases_str,
                "MaxShear(tonf)": round(max_shear, 3)
            })
            
    print(f"--- 資料擷取完成，共找到 {len(all_beams_data)} 根梁。 ---")
    return all_beams_data

# ==============================================================================
# 步驟 3: 將資料輸出成 CSV 檔案
# ==============================================================================

def export_to_csv(data_list, filename):
    """將字典列表匯出成 CSV 檔案。"""
    if not data_list:
        print("沒有資料可供匯出。")
        return

    try:
        # 使用 os.path.join 確保路徑分隔符正確
        filepath = os.path.join(os.getcwd(), filename)
        
        # 取得標頭 (headers)
        headers = data_list[0].keys()
        
        # 寫入 CSV
        with open(filepath, 'w', newline='', encoding='utf-8-sig') as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=headers)
            writer.writeheader()
            writer.writerows(data_list)
            
        print(f"\n成功將資料匯出至: {filepath}")
    except Exception as e:
        print(f"匯出 CSV 檔案時發生錯誤: {e}")

# ==============================================================================
# 主程式執行區塊
# ==============================================================================

if __name__ == "__main__":
    print("--- 鋼梁接合設計資料擷取腳本 ---")
    
    # 步驟 1: 連接 ETABS
    SapModel, ETABSv1 = connect_to_etabs()
    
    if SapModel:
        # 提醒使用者
        input("\n>>> 請按 Enter 繼續執行。繼續前，請務必確認 ETABS 模型已經完成分析與鋼構件設計... <<<")

        # 設定單位為 ton-m-C，以確保輸出的力量單位一致
        ret = SapModel.SetPresentUnits(ETABSv1.eUnits.Ton_m_C)
        if ret == 0:
            print("\n已將 ETABS 模型單位設定為 Ton, m, C。")
        else:
            print("警告：設定 ETABS 單位失敗。")
        
        # 步驟 2: 擷取資料
        beam_data = get_beam_data_for_connections(SapModel, ETABSv1)
        
        # 步驟 3: 匯出資料
        export_to_csv(beam_data, OUTPUT_CSV_FILE)
        
        print("\n--- 腳本執行完畢 ---")
    else:
        print("\n--- 連接 ETABS 失敗，腳本終止 ---")