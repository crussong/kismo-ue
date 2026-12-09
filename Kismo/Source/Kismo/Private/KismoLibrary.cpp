#include "KismoLibrary.h"
#include "Runtime/Launch/Resources/Version.h"

// Engine differences, checked on 5.3, 5.7 and 5.8 (5.4 to 5.6: the switches are a guess until built there)
#define KISMO_UE_AT_LEAST(Minor) (ENGINE_MAJOR_VERSION > 5 || (ENGINE_MAJOR_VERSION == 5 && ENGINE_MINOR_VERSION >= (Minor)))
#if KISMO_UE_AT_LEAST(7)
#define KISMO_MATERIAL_TARGET GMaxRHIShaderPlatform   // material resources are per shader platform
#else
#define KISMO_MATERIAL_TARGET GMaxRHIFeatureLevel
#endif

#include "UObject/CoreNetTypes.h"
#include "Blueprint/WidgetTree.h"
#include "Components/CanvasPanel.h"
#include "Components/PanelWidget.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraphUtilities.h"
#include "Engine/Blueprint.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/CompilerResultsLog.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "Logging/TokenizedMessage.h"
#include "UObject/Package.h"
#include "WidgetBlueprint.h"
#include "WidgetBlueprintEditorUtils.h"
#include "EdGraphSchema_K2.h"
#include "K2Node_CallFunction.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"
#include "Blueprint/UserWidget.h"
#include "Editor.h"
#include "Engine/TextureRenderTarget2D.h"
#include "GraphEditor.h"
#include "SGraphPanel.h"
#include "Styling/CoreStyle.h"
#include "Widgets/Layout/SBorder.h"
#include "ImageCore.h"
#include "ImageUtils.h"
#include "Misc/Paths.h"
#include "Misc/PackageName.h"
#include "RenderingThread.h"
#include "AssetCompilingManager.h"
#include "ContentStreaming.h"
#include "Slate/WidgetRenderer.h"
#include "Framework/Application/SlateApplication.h"
#include "Materials/Material.h"
#include "Materials/MaterialExpression.h"
#include "Materials/MaterialExpressionComment.h"
#include "Materials/MaterialExpressionTextureBase.h"
#include "MaterialGraph/MaterialGraph.h"
#include "MaterialGraph/MaterialGraphNode.h"
#include "MaterialGraph/MaterialGraphNode_Comment.h"
#include "MaterialGraph/MaterialGraphNode_Root.h"
#include "Materials/MaterialAttributeDefinitionMap.h"
#include "Internationalization/Text.h"
#include "MaterialGraph/MaterialGraphSchema.h"
#include "MaterialShared.h"
#include "RHIGlobals.h"
#include "Engine/SimpleConstructionScript.h"
#include "Engine/SCS_Node.h"
#include "Engine/BlueprintGeneratedClass.h"
#if __has_include("StructUtils/UserDefinedStruct.h")
#include "StructUtils/UserDefinedStruct.h"  // UE 5.5+
#else
#include "Engine/UserDefinedStruct.h"
#endif
#include "Engine/UserDefinedEnum.h"
#include "Kismet2/StructureEditorUtils.h"
#include "Kismet2/EnumEditorUtils.h"
#include "UserDefinedStructure/UserDefinedStructEditorData.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "Components/SceneComponent.h"
#include "GameFramework/Actor.h"
#include "Animation/AnimBlueprint.h"
#include "Animation/Skeleton.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "IMaterialEditor.h"
#include "MaterialEditorUtilities.h"
#include "Subsystems/AssetEditorSubsystem.h"
#include "Toolkits/ToolkitManager.h"
#include "ShaderCompiler.h"
#include "Misc/ScopeExit.h"
#include "CanvasTypes.h"
#include "CanvasItem.h"
#include "SGraphNode.h"
#include "TextureResource.h"

// ---------------------------------------------------------------------------------------------------------------
// Graphs of any asset: Blueprints (also widget and Animation Blueprints) and materials
// ---------------------------------------------------------------------------------------------------------------
static UEdGraph* KismoFindGraph(UBlueprint* Blueprint, FName GraphName)
{
	TArray<UEdGraph*> Graphs;
	Blueprint->GetAllGraphs(Graphs);
	for (UEdGraph* Graph : Graphs)
	{
		if (Graph && Graph->GetFName() == GraphName)
		{
			return Graph;
		}
	}
	return nullptr;
}

/** The material's graph, created and filled from its expressions if needed (normally only the material editor does that). */
static UMaterialGraph* KismoMaterialGraph(UMaterial* Material)
{
	bool bRebuild = false;
	if (!Material->MaterialGraph)
	{
		Material->MaterialGraph = CastChecked<UMaterialGraph>(FBlueprintEditorUtils::CreateNewGraph(Material, NAME_None, UMaterialGraph::StaticClass(), UMaterialGraphSchema::StaticClass()));
		bRebuild = true;
	}
	UMaterialGraph* Graph = Material->MaterialGraph;
	Graph->Material = Material;
	Graph->MaterialFunction = nullptr;
	// Without a material editor nobody answers these; node widgets call them
	if (!Graph->RealtimeDelegate.IsBound())
	{
		Graph->RealtimeDelegate.BindLambda([]() { return false; });
	}
	if (!Graph->MaterialDirtyDelegate.IsBound())
	{
		Graph->MaterialDirtyDelegate.BindLambda([]() {});
	}
	if (!Graph->ToggleCollapsedDelegate.IsBound())
	{
		Graph->ToggleCollapsedDelegate.BindLambda([](UMaterialExpression*) {});
	}
	if (!bRebuild)
	{
		// The graph is only a view of the material's expressions: rebuild it when it no longer shows them
		int32 Shown = 0;
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node))
			{
				if (!MaterialNode->MaterialExpression || MaterialNode->MaterialExpression->Material != Material)
				{
					bRebuild = true;
					break;
				}
				++Shown;
			}
			else if (UMaterialGraphNode_Comment* Comment = Cast<UMaterialGraphNode_Comment>(Node))
			{
				if (!Comment->MaterialExpressionComment)
				{
					bRebuild = true;
					break;
				}
				++Shown;
			}
		}
		int32 Expected = 0;
		for (UMaterialExpression* Expression : Material->GetExpressions())
		{
			if (Expression && !Expression->SubgraphExpression)
			{
				++Expected;
			}
		}
		for (UMaterialExpressionComment* Comment : Material->GetEditorComments())
		{
			if (Comment && !Comment->SubgraphExpression)
			{
				++Expected;
			}
		}
		bRebuild = bRebuild || Shown != Expected || !Graph->RootNode;
	}
	if (bRebuild)
	{
		Graph->RebuildGraph();
	}
	return Graph;
}

static UEdGraph* KismoGraph(UObject* Asset, FName GraphName)
{
	if (UBlueprint* Blueprint = Cast<UBlueprint>(Asset))
	{
		return KismoFindGraph(Blueprint, GraphName);
	}
	if (UMaterial* Material = Cast<UMaterial>(Asset))
	{
		// A material has one graph, listed as "Material".
		return (GraphName.IsNone() || GraphName == FName(TEXT("Material"))) ? KismoMaterialGraph(Material) : nullptr;
	}
	return nullptr;
}

/** After a change: Blueprints get marked for recompiling, materials take the graph's links into their expressions. */
static void KismoTouched(UObject* Asset, bool bStructural)
{
	if (UBlueprint* Blueprint = Cast<UBlueprint>(Asset))
	{
		if (bStructural)
		{
			FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		}
		else
		{
			FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
		}
	}
	else if (UMaterial* Material = Cast<UMaterial>(Asset))
	{
		if (Material->MaterialGraph)
		{
			Material->MaterialGraph->LinkMaterialExpressionsFromGraph();
		}
		Material->MarkPackageDirty();
	}
}

/** Del on one node (like FMaterialEditor::DeleteNodesInternal for materials). */
static void KismoDeleteNode(UObject* Asset, UEdGraphNode* Node)
{
	if (UMaterial* Material = Cast<UMaterial>(Asset))
	{
		Material->Modify();
		Node->Modify();
		Node->BreakAllNodeLinks();
		if (UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node))
		{
			if (UMaterialExpression* Expression = MaterialNode->MaterialExpression)
			{
				Expression->Modify();
				Material->GetExpressionCollection().RemoveExpression(Expression);
				Material->RemoveExpressionParameter(Expression);
				Expression->MarkAsGarbage();
			}
		}
		else if (UMaterialGraphNode_Comment* Comment = Cast<UMaterialGraphNode_Comment>(Node))
		{
			if (Comment->MaterialExpressionComment)
			{
				Comment->MaterialExpressionComment->Modify();
				Material->GetExpressionCollection().RemoveComment(Comment->MaterialExpressionComment);
			}
		}
		FBlueprintEditorUtils::RemoveNode(nullptr, Node, /*bDontRecompile=*/true);
		return;
	}
	FBlueprintEditorUtils::RemoveNode(Cast<UBlueprint>(Asset), Node, /*bDontRecompile=*/true);
}

/** After Ctrl+V: pasted material nodes become expressions of the material (like FMaterialEditor::PasteNodesHere). */
static void KismoAfterPaste(UObject* Asset, UEdGraph* Graph, const TSet<UEdGraphNode*>& Pasted)
{
	UMaterial* Material = Cast<UMaterial>(Asset);
	UMaterialGraph* MaterialGraph = Cast<UMaterialGraph>(Graph);
	if (!Material || !MaterialGraph)
	{
		return;
	}
	TArray<UMaterialExpression*> NewExpressions;
	for (UEdGraphNode* Node : Pasted)
	{
		if (UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node))
		{
			MaterialNode->RealtimeDelegate = MaterialGraph->RealtimeDelegate;
			MaterialNode->MaterialDirtyDelegate = MaterialGraph->MaterialDirtyDelegate;
			MaterialNode->bPreviewNeedsUpdate = false;
			UMaterialExpression* Expression = MaterialNode->MaterialExpression;
			if (!Expression)
			{
				continue;
			}
			Expression->Material = Material;
			Expression->Function = nullptr;
			Expression->SubgraphExpression = MaterialGraph->SubgraphExpression;
			if (Expression->HasAParameterName())
			{
				Expression->ValidateParameterName();
			}
			NewExpressions.Add(Expression);
			Material->GetExpressionCollection().AddExpression(Expression);
			Expression->UpdateMaterialExpressionGuid(true, true);
			if (UMaterialExpressionTextureBase* Texture = Cast<UMaterialExpressionTextureBase>(Expression))
			{
				Texture->IsDefaultMeshpaintTexture = false;
			}
			Expression->UpdateParameterGuid(true, true);
			Material->AddExpressionParameter(Expression, Material->EditorParameters);
		}
		else if (UMaterialGraphNode_Comment* Comment = Cast<UMaterialGraphNode_Comment>(Node))
		{
			Comment->MaterialDirtyDelegate = MaterialGraph->MaterialDirtyDelegate;
			if (Comment->MaterialExpressionComment)
			{
				Comment->MaterialExpressionComment->Material = Material;
				Comment->MaterialExpressionComment->Function = nullptr;
				Comment->MaterialExpressionComment->SubgraphExpression = MaterialGraph->SubgraphExpression;
				Material->GetExpressionCollection().AddComment(Comment->MaterialExpressionComment);
			}
		}
	}
	for (UMaterialExpression* Expression : NewExpressions)
	{
		Expression->PostCopyNode(NewExpressions);
	}
}

// ---------------------------------------------------------------------------------------------------------------
// Kept nodes: the editor neither deletes nor pastes them (Output Pose, material result, state machine entry, ...).
// A replace keeps them and gives them the position and links of their block in the text.
// ---------------------------------------------------------------------------------------------------------------
struct FKismoTextPin
{
	FString Name;
	FString Id;
	bool bOutput = false;
	TArray<TPair<FString, FString>> Links;  // node name, pin id
};

struct FKismoTextBlock
{
	FString Class;
	FString Name;
	bool bHasX = false;
	bool bHasY = false;
	int32 X = 0;
	int32 Y = 0;
	TArray<FKismoTextPin> Pins;
};

static TArray<FKismoTextBlock> KismoParseBlocks(const FString& Text)
{
	TArray<FKismoTextBlock> Blocks;
	TArray<FString> Lines;
	Text.ParseIntoArrayLines(Lines, false);
	int32 Depth = 0;
	for (const FString& Raw : Lines)
	{
		const FString Line = Raw.TrimStartAndEnd();
		if (Line.StartsWith(TEXT("Begin Object")))
		{
			if (Depth == 0)
			{
				FKismoTextBlock& Block = Blocks.AddDefaulted_GetRef();
				FParse::Value(*Line, TEXT("Class="), Block.Class);
				FParse::Value(*Line, TEXT("Name="), Block.Name);
			}
			++Depth;
			continue;
		}
		if (Line.StartsWith(TEXT("End Object")))
		{
			Depth = FMath::Max(0, Depth - 1);
			continue;
		}
		if (Depth != 1 || Blocks.Num() == 0)
		{
			continue;
		}
		FKismoTextBlock& Block = Blocks.Last();
		if (Line.StartsWith(TEXT("NodePosX=")))
		{
			Block.X = FCString::Atoi(*Line.Mid(9));
			Block.bHasX = true;
		}
		else if (Line.StartsWith(TEXT("NodePosY=")))
		{
			Block.Y = FCString::Atoi(*Line.Mid(9));
			Block.bHasY = true;
		}
		else if (Line.StartsWith(TEXT("CustomProperties Pin (")))
		{
			FKismoTextPin& Pin = Block.Pins.AddDefaulted_GetRef();
			FParse::Value(*Line, TEXT("PinId="), Pin.Id);
			FParse::Value(*Line, TEXT("PinName="), Pin.Name);
			Pin.bOutput = Line.Contains(TEXT("Direction=\"EGPD_Output\""));
			const int32 Start = Line.Find(TEXT("LinkedTo=("));
			if (Start != INDEX_NONE)
			{
				const int32 Open = Start + 10;
				const int32 Close = Line.Find(TEXT(")"), ESearchCase::CaseSensitive, ESearchDir::FromStart, Open);
				TArray<FString> Items;
				Line.Mid(Open, Close - Open).ParseIntoArray(Items, TEXT(","));
				for (const FString& Item : Items)
				{
					FString NodeName, PinId;
					if (Item.TrimStartAndEnd().Split(TEXT(" "), &NodeName, &PinId))
					{
						Pin.Links.Emplace(NodeName, PinId);
					}
				}
			}
		}
	}
	return Blocks;
}

/** The English name of a material output pin, for an editor that shows them translated (bTranslated: some pin's text
    differs from its source): the text's source where it has one, else (a name built at runtime in the editor's
    language) the attribute's name, e.g. "SubsurfaceColor". */
static FString KismoMaterialInputEnglish(const FMaterialInputInfo& Input, bool bTranslated)
{
	const FString Shown = Input.GetName().ToString();
	if (!bTranslated)
	{
		return Shown;
	}
	const FString* Source = FTextInspector::GetSourceString(Input.GetName());
	if (Source && *Source != Shown)
	{
		return *Source;
	}
	const FString& Attribute = FMaterialAttributeDefinitionMap::GetAttributeName(Input.GetProperty());
	// Still English when it is the attribute's name with spaces, possibly with a note ("Refraction (Disabled)")
	return Shown.Replace(TEXT(" "), TEXT("")).StartsWith(Attribute, ESearchCase::IgnoreCase) ? Shown : Attribute;
}

/** A pin by name. The material output's pins are named in the editor's language ("Basisfarbe" in a German editor):
    there the English name ("Base Color") works too. */
static UEdGraphPin* KismoFindPinByName(UEdGraphNode* Node, const FString& Name, EEdGraphPinDirection Direction = EGPD_MAX)
{
	if (!Node)
	{
		return nullptr;
	}
	if (UEdGraphPin* Pin = Node->FindPin(FName(*Name), Direction))
	{
		return Pin;
	}
	if (UMaterialGraphNode_Root* Root = Cast<UMaterialGraphNode_Root>(Node))
	{
		if (UMaterialGraph* Graph = Cast<UMaterialGraph>(Root->GetGraph()))
		{
			const FString Wanted = Name.Replace(TEXT(" "), TEXT(""));
			for (const FMaterialInputInfo& Input : Graph->MaterialInputs)
			{
				const FString* Source = FTextInspector::GetSourceString(Input.GetName());
				const FString& Attribute = FMaterialAttributeDefinitionMap::GetAttributeName(Input.GetProperty());
				if ((Source && Source->Replace(TEXT(" "), TEXT("")).Equals(Wanted, ESearchCase::IgnoreCase)) ||
					Attribute.Replace(TEXT(" "), TEXT("")).Equals(Wanted, ESearchCase::IgnoreCase))
				{
					return Node->FindPin(FName(*Input.GetName().ToString()), Direction);
				}
			}
			// A name the engine extends with the material's state ("Opacity Override" for Opacity while a Substrate
			// front material is connected): the input whose attribute name is the longest start of the wanted name
			const FMaterialInputInfo* Best = nullptr;
			int32 BestLength = 0;
			for (const FMaterialInputInfo& Input : Graph->MaterialInputs)
			{
				const FString Attribute = FMaterialAttributeDefinitionMap::GetAttributeName(Input.GetProperty()).Replace(TEXT(" "), TEXT(""));
				if (Attribute.Len() > BestLength && Wanted.StartsWith(Attribute, ESearchCase::IgnoreCase))
				{
					Best = &Input;
					BestLength = Attribute.Len();
				}
			}
			if (Best)
			{
				return Node->FindPin(FName(*Best->GetName().ToString()), Direction);
			}
		}
	}
	return nullptr;
}

static UEdGraphNode* KismoFindNode(UEdGraph* Graph, FName Name)
{
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node && Node->GetFName() == Name)
		{
			return Node;
		}
	}
	return nullptr;
}

/** Gives each kept node that the import refused the position and links of the text block of its class. */
static int32 KismoMergeRefused(UEdGraph* Graph, const TArray<UEdGraphNode*>& Kept, const FString& Text, TArray<FString>& OutImported)
{
	const TArray<FKismoTextBlock> Blocks = KismoParseBlocks(Text);
	TMap<FString, const FKismoTextPin*> PinsById;
	for (const FKismoTextBlock& Block : Blocks)
	{
		for (const FKismoTextPin& Pin : Block.Pins)
		{
			PinsById.Add(Pin.Id, &Pin);
		}
	}
	TSet<UEdGraphNode*> Used;
	int32 Merged = 0;
	for (const FKismoTextBlock& Block : Blocks)
	{
		UClass* Class = FindObject<UClass>(nullptr, *Block.Class);
		const UEdGraphNode* Default = Class ? Cast<UEdGraphNode>(Class->GetDefaultObject()) : nullptr;
		if (!Default || Default->CanDuplicateNode())
		{
			continue;  // imported normally (or not a node)
		}
		UEdGraphNode* Target = nullptr;
		for (UEdGraphNode* Node : Kept)
		{
			if (Node && Node->GetClass() == Class && !Used.Contains(Node))
			{
				Target = Node;
				break;
			}
		}
		if (!Target)
		{
			continue;
		}
		Used.Add(Target);
		Target->Modify();
		if (Block.bHasX || Block.bHasY)
		{
			Target->NodePosX = Block.X;
			Target->NodePosY = Block.Y;
		}
		for (const FKismoTextPin& TextPin : Block.Pins)
		{
			UEdGraphPin* Mine = KismoFindPinByName(Target, TextPin.Name, TextPin.bOutput ? EGPD_Output : EGPD_Input);
			if (!Mine)
			{
				continue;
			}
			for (const TPair<FString, FString>& Link : TextPin.Links)
			{
				UEdGraphNode* Other = KismoFindNode(Graph, FName(*Link.Key));
				if (!Other)
				{
					continue;
				}
				UEdGraphPin* OtherPin = nullptr;
				FGuid Id;
				if (FGuid::Parse(Link.Value, Id))
				{
					for (UEdGraphPin* Pin : Other->Pins)
					{
						if (Pin && Pin->PinId == Id)
						{
							OtherPin = Pin;
							break;
						}
					}
				}
				if (!OtherPin)
				{
					if (const FKismoTextPin* const* Described = PinsById.Find(Link.Value))
					{
						OtherPin = KismoFindPinByName(Other, (*Described)->Name, (*Described)->bOutput ? EGPD_Output : EGPD_Input);
					}
				}
				if (OtherPin && !Mine->LinkedTo.Contains(OtherPin))
				{
					Mine->MakeLinkTo(OtherPin);
				}
			}
		}
		OutImported.Add(Target->GetName());
		++Merged;
	}
	return Merged;
}

TArray<FString> UKismoLibrary::ListGraphs(UObject* Asset)
{
	TArray<FString> Names;
	if (UBlueprint* Blueprint = Cast<UBlueprint>(Asset))
	{
		TArray<UEdGraph*> Graphs;
		Blueprint->GetAllGraphs(Graphs);
		for (UEdGraph* Graph : Graphs)
		{
			if (Graph)
			{
				Names.Add(Graph->GetName());
			}
		}
	}
	else if (Cast<UMaterial>(Asset))
	{
		Names.Add(TEXT("Material"));
	}
	return Names;
}

int32 UKismoLibrary::ReplaceGraphNodes(UObject* Asset, FName GraphName, const FString& Text, int32& OutRemoved, TArray<FString>& OutImported)
{
	OutRemoved = 0;
	OutImported.Reset();
	UEdGraph* Graph = KismoGraph(Asset, GraphName);
	if (!Graph)
	{
		return -1;
	}
	Asset->Modify();
	Graph->Modify();

	// Ctrl+A, Del. Nodes the editor never deletes stay (function entry, Output Pose, material result, ...): the graph is
	// defined by them.
	TArray<UEdGraphNode*> Kept;
	TArray<UEdGraphNode*> Old = Graph->Nodes;
	for (UEdGraphNode* Node : Old)
	{
		if (!Node)
		{
			continue;
		}
		if (!Node->CanUserDeleteNode())
		{
			Node->Modify();
			Node->BreakAllNodeLinks();
			Kept.Add(Node);
			continue;
		}
		KismoDeleteNode(Asset, Node);
		++OutRemoved;
	}

	// Ctrl+V (like the editors' PasteNodesHere: import, then fresh GUIDs). The editor refuses a pasted function entry while
	// the graph has one (UK2Node_FunctionEntry::IsCompatibleWithGraph), so kept nodes leave the node list during the import.
	for (UEdGraphNode* Node : Kept)
	{
		Graph->Nodes.Remove(Node);
	}
	TSet<UEdGraphNode*> Pasted;
	FEdGraphUtilities::ImportNodesFromText(Graph, Text, Pasted);
	for (UEdGraphNode* Node : Kept)
	{
		Graph->Nodes.Add(Node);
	}
	KismoAfterPaste(Asset, Graph, Pasted);
	TArray<UEdGraphNode*> Duplicates;
	TSet<UEdGraphNode*> MergedInto;
	for (UEdGraphNode* Node : Pasted)
	{
		if (!Node)
		{
			continue;
		}
		Node->CreateNewGuid();
		OutImported.Add(Node->GetName());
		for (UEdGraphNode* Keep : Kept)
		{
			if (Keep->GetClass() == Node->GetClass() && !MergedInto.Contains(Keep))
			{
				MergedInto.Add(Keep);
				Duplicates.Add(Node);
				// A pasted copy of a kept node (e.g. the function entry) merges into it: links, position, local variables
				for (UEdGraphPin* Pin : Node->Pins)
				{
					UEdGraphPin* Target = Pin ? Keep->FindPin(Pin->PinName, Pin->Direction) : nullptr;
					if (!Target)
					{
						continue;
					}
					TArray<UEdGraphPin*> Links = Pin->LinkedTo;
					for (UEdGraphPin* Other : Links)
					{
						Pin->BreakLinkTo(Other);
						Target->MakeLinkTo(Other);
					}
				}
				Keep->NodePosX = Node->NodePosX;
				Keep->NodePosY = Node->NodePosY;
				UK2Node_FunctionEntry* KeptEntry = Cast<UK2Node_FunctionEntry>(Keep);
				UK2Node_FunctionEntry* PastedEntry = Cast<UK2Node_FunctionEntry>(Node);
				if (KeptEntry && PastedEntry && PastedEntry->LocalVariables.Num() > 0)
				{
					KeptEntry->LocalVariables = PastedEntry->LocalVariables;
				}
				break;
			}
		}
	}
	for (UEdGraphNode* Node : Duplicates)
	{
		const FString PastedName = Node->GetName();
		KismoDeleteNode(Asset, Node);
		// The deleted copy gives up its name, so it can't block the one the kept node takes back below
		Node->Rename(*MakeUniqueObjectName(GetTransientPackage(), Node->GetClass()).ToString(), GetTransientPackage(),
			REN_DontCreateRedirectors | REN_NonTransactional | REN_DoNotDirty);
		OutImported.Remove(PastedName);
	}
	// A kept node takes back the name its block has in the text (the paste had to rename one of the two), so node
	// names stay the same over export, apply, export and patches written against an earlier export keep working
	for (UEdGraphNode* Keep : MergedInto)
	{
		const FString Marker = FString::Printf(TEXT("Class=%s Name=\""), *Keep->GetClass()->GetPathName());
		const int32 At = Text.Find(Marker);
		if (At == INDEX_NONE)
		{
			continue;
		}
		const int32 Start = At + Marker.Len();
		const int32 End = Text.Find(TEXT("\""), ESearchCase::CaseSensitive, ESearchDir::FromStart, Start);
		const FString Wanted = End > Start ? Text.Mid(Start, End - Start) : FString();
		if (!Wanted.IsEmpty() && Wanted != Keep->GetName() &&
			!StaticFindObjectFast(nullptr, Keep->GetOuter(), FName(*Wanted)) &&
			Keep->Rename(*Wanted, nullptr, REN_DontCreateRedirectors | REN_Test))
		{
			Keep->Rename(*Wanted, nullptr, REN_DontCreateRedirectors);
		}
		OutImported.Add(Keep->GetName());
	}
	// Kept nodes the import refused take the links of their block in the text
	const int32 Merged = KismoMergeRefused(Graph, Kept, Text, OutImported);
	KismoTouched(Asset, true);
	return Pasted.Num() + Merged;
}

int32 UKismoLibrary::ExportGraphNodes(UObject* Asset, FName GraphName, FString& OutText)
{
	OutText.Reset();
	UEdGraph* Graph = KismoGraph(Asset, GraphName);
	if (!Graph)
	{
		return -1;
	}
	// Ctrl+A, Ctrl+C (like the editors' CopySelectedNodes), the nodes the editor can't copy included: their links and
	// positions are part of the graph, and ReplaceGraphNodes puts them back
	TSet<UObject*> Nodes;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node)
		{
			Node->PrepareForCopying();
			Nodes.Add(Node);
		}
	}
	FEdGraphUtilities::ExportNodesToText(Nodes, OutText);
	if (UMaterialGraph* MaterialGraph = Cast<UMaterialGraph>(Graph))
	{
		// The material output's pins in English, so the text works in an editor of any language
		bool bTranslated = false;
		for (const FMaterialInputInfo& Input : MaterialGraph->MaterialInputs)
		{
			const FString* Source = FTextInspector::GetSourceString(Input.GetName());
			bTranslated = bTranslated || (Source && *Source != Input.GetName().ToString());
		}
		for (const FMaterialInputInfo& Input : MaterialGraph->MaterialInputs)
		{
			const FString English = KismoMaterialInputEnglish(Input, bTranslated);
			const FString Shown = Input.GetName().ToString();
			if (English != Shown)
			{
				OutText.ReplaceInline(*FString::Printf(TEXT("PinName=\"%s\",PinType.PinCategory=\"materialinput\""), *Shown),
					*FString::Printf(TEXT("PinName=\"%s\",PinType.PinCategory=\"materialinput\""), *English), ESearchCase::CaseSensitive);
			}
		}
	}
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		// Material expressions go back to the material after copying
		if (UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node))
		{
			MaterialNode->PostCopyNode();
		}
		else if (UMaterialGraphNode_Comment* Comment = Cast<UMaterialGraphNode_Comment>(Node))
		{
			Comment->PostCopyNode();
		}
	}
	return Nodes.Num();
}

int32 UKismoLibrary::ExportWidgetTree(UWidgetBlueprint* Blueprint, FString& OutText)
{
	OutText.Reset();
	if (!Blueprint || !Blueprint->WidgetTree)
	{
		return -1;
	}
	UWidget* Root = Blueprint->WidgetTree->RootWidget;
	if (!Root)
	{
		return 0;
	}
	// Root selected, Ctrl+C (like FWidgetBlueprintEditorUtils::CopyWidgetsInternal)
	TArray<UWidget*> Widgets;
	Widgets.Add(Root);
	UWidgetTree::GetChildWidgets(Root, Widgets);
	FWidgetBlueprintEditorUtils::ExportWidgetsToText(Widgets, OutText);
	return Widgets.Num();
}

int32 UKismoLibrary::ReplaceWidgetTree(UWidgetBlueprint* Blueprint, const FString& Text)
{
	if (!Blueprint || !Blueprint->WidgetTree)
	{
		return -1;
	}
	UWidgetTree* Tree = Blueprint->WidgetTree;
	Blueprint->Modify();
	Tree->Modify();

	// Ctrl+A, Del: detach every widget and rename it out of the way, so its name is free for the import
	TArray<UWidget*> Old;
	Tree->GetAllWidgets(Old);
	for (UWidget* Widget : Old)
	{
		if (!Widget)
		{
			continue;
		}
		Widget->RemoveFromParent();
		const FName Gone = MakeUniqueObjectName(GetTransientPackage(), Widget->GetClass(), FName(*(Widget->GetName() + TEXT("_KismoOld"))));
		Widget->Rename(*Gone.ToString(), GetTransientPackage(), REN_DontCreateRedirectors | REN_NonTransactional | REN_DoNotDirty);
		Widget->MarkAsGarbage();
	}
	Tree->RootWidget = nullptr;

	// Ctrl+V
	TSet<UWidget*> Pasted;
	TMap<FName, UWidgetSlotPair*> SlotData;
	FWidgetBlueprintEditorUtils::ImportWidgetsFromText(Blueprint, Text, Pasted, SlotData);
	TArray<UWidget*> Roots;
	for (UWidget* Widget : Pasted)
	{
		if (Widget && Widget->GetParent() == nullptr)
		{
			Roots.Add(Widget);
		}
	}
	if (Roots.Num() == 1)
	{
		Tree->RootWidget = Roots[0];
	}
	else if (Roots.Num() > 1)
	{
		UCanvasPanel* Canvas = Tree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass());
		Tree->RootWidget = Canvas;
		for (UWidget* Root : Roots)
		{
			Canvas->AddChild(Root);
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return Pasted.Num();
}

TArray<FString> UKismoLibrary::CompileWithLog(UObject* Asset)
{
	TArray<FString> Lines;
	if (UMaterial* Material = Cast<UMaterial>(Asset))
	{
		// Like Apply in the material editor, then wait for the shaders and collect the compiler's errors
		if (Material->MaterialGraph)
		{
			Material->MaterialGraph->LinkMaterialExpressionsFromGraph();
		}
		Material->PreEditChange(nullptr);
		Material->PostEditChange();
		int32 Errors = 0;
		FMaterialResource* Resource = IsRunningCommandlet() ? nullptr : Material->GetMaterialResource(KISMO_MATERIAL_TARGET);
		if (!Resource)
		{
			// Without a renderer (commandlet) the material keeps no shaders: compile one resource ourselves. It stays
			// alive: deleting it right after the compile crashes the shader compiler.
			static TArray<FMaterialResource*> Kept;
			FMaterialResource* Own = Material->AllocateResource();
			Own->SetMaterial(Material, nullptr, KISMO_MATERIAL_TARGET, EMaterialQualityLevel::High);
			Own->CacheShaders(GMaxRHIShaderPlatform, EMaterialShaderPrecompileMode::Synchronous);
			Kept.Add(Own);
			Resource = Own;
		}
		Resource->FinishCompilation();
		FlushRenderingCommands();
		for (const FString& Error : Resource->GetCompileErrors())
		{
			Lines.Add(FString::Printf(TEXT("Error: %s"), *Error));
			++Errors;
		}
		Lines.Add(FString::Printf(TEXT("Status: %d errors, 0 warnings"), Errors));
		return Lines;
	}
	UBlueprint* Blueprint = Cast<UBlueprint>(Asset);
	if (!Blueprint)
	{
		Lines.Add(TEXT("Error: not a Blueprint or material"));
		return Lines;
	}
	FCompilerResultsLog Results;
	Results.bSilentMode = true;
	FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::SkipGarbageCollection, &Results);
	for (const TSharedRef<FTokenizedMessage>& Message : Results.Messages)
	{
		const TCHAR* Kind = TEXT("Note");
		switch (Message->GetSeverity())
		{
		case EMessageSeverity::Error: Kind = TEXT("Error"); break;
		case EMessageSeverity::PerformanceWarning:
		case EMessageSeverity::Warning: Kind = TEXT("Warning"); break;
		default: break;
		}
		Lines.Add(FString::Printf(TEXT("%s: %s"), Kind, *Message->ToText().ToString()));
	}
	Lines.Add(FString::Printf(TEXT("Status: %d errors, %d warnings"), Results.NumErrors, Results.NumWarnings));
	return Lines;
}

FString UKismoLibrary::AddOverrideForwarder(UBlueprint* Blueprint, FName OverrideName, FName EventName)
{
	if (!Blueprint || !Blueprint->ParentClass)
	{
		return TEXT("Error: no Blueprint");
	}
	UFunction* Parent = Blueprint->ParentClass->FindFunctionByName(OverrideName);
	if (!Parent)
	{
		return TEXT("Error: parent function not found");
	}
	if (UEdGraph* Old = KismoFindGraph(Blueprint, OverrideName))
	{
		FBlueprintEditorUtils::RemoveGraph(Blueprint, Old, EGraphRemoveFlags::Recompile);
	}
	UEdGraph* Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, OverrideName, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
	FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, /*bIsUserCreated=*/false, Parent->GetOwnerClass());

	UK2Node_FunctionEntry* Entry = nullptr;
	UK2Node_FunctionResult* Result = nullptr;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (!Entry) { Entry = Cast<UK2Node_FunctionEntry>(Node); }
		if (!Result) { Result = Cast<UK2Node_FunctionResult>(Node); }
	}
	if (!Entry)
	{
		return TEXT("Error: no entry node");
	}
	if (!Result)
	{
		FGraphNodeCreator<UK2Node_FunctionResult> Creator(*Graph);
		Result = Creator.CreateNode();
		Result->FunctionReference = Entry->FunctionReference;
		Result->NodePosX = 700;
		Creator.Finalize();
	}

	UFunction* Target = Blueprint->SkeletonGeneratedClass ? Blueprint->SkeletonGeneratedClass->FindFunctionByName(EventName) : nullptr;
	if (!Target && Blueprint->GeneratedClass)
	{
		Target = Blueprint->GeneratedClass->FindFunctionByName(EventName);
	}
	if (!Target)
	{
		return TEXT("Error: event not found (compile the event graph first)");
	}
	FGraphNodeCreator<UK2Node_CallFunction> CallCreator(*Graph);
	UK2Node_CallFunction* Call = CallCreator.CreateNode();
	Call->FunctionReference.SetSelfMember(EventName);
	Call->NodePosX = 350;
	CallCreator.Finalize();

	const UEdGraphSchema_K2* K2 = GetDefault<UEdGraphSchema_K2>();
	UEdGraphPin* EntryThen = K2->FindExecutionPin(*Entry, EGPD_Output);
	UEdGraphPin* CallExec = Call->GetExecPin();
	UEdGraphPin* CallThen = Call->GetThenPin();
	UEdGraphPin* ResultExec = K2->FindExecutionPin(*Result, EGPD_Input);
	int32 Linked = 0;
	if (EntryThen && CallExec) { K2->TryCreateConnection(EntryThen, CallExec); }
	if (CallThen && ResultExec) { K2->TryCreateConnection(CallThen, ResultExec); }
	for (UEdGraphPin* Pin : Entry->Pins)
	{
		if (Pin->Direction != EGPD_Output || Pin->PinType.PinCategory == UEdGraphSchema_K2::PC_Exec)
		{
			continue;
		}
		if (UEdGraphPin* In = Call->FindPin(Pin->PinName, EGPD_Input))
		{
			if (K2->TryCreateConnection(Pin, In)) { ++Linked; }
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: %s -> %s, %d parameters"), *OverrideName.ToString(), *EventName.ToString(), Linked);
}


bool UKismoLibrary::AddMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory)
{
	if (!Blueprint || Name.IsNone() || PinCategory.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = PinCategory;
	Type.PinSubCategory = PinSubCategory;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddArrayMemberVariable(UBlueprint* Blueprint, FName Name, FName PinCategory, FName PinSubCategory)
{
	if (!Blueprint || Name.IsNone() || PinCategory.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = PinCategory;
	Type.PinSubCategory = PinSubCategory;
	Type.ContainerType = EPinContainerType::Array;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddObjectMemberVariable(UBlueprint* Blueprint, FName Name, const FString& ClassPath)
{
	if (!Blueprint || Name.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	UClass* Class = LoadObject<UClass>(nullptr, *ClassPath);
	if (!Class)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = UEdGraphSchema_K2::PC_Object;
	Type.PinSubCategoryObject = Class;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}


bool UKismoLibrary::AddStructMemberVariable(UBlueprint* Blueprint, FName Name, const FString& StructPath, bool bArray)
{
	if (!Blueprint || Name.IsNone())
	{
		return false;
	}
	if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
	{
		return false;
	}
	UScriptStruct* Struct = LoadObject<UScriptStruct>(nullptr, *StructPath);
	if (!Struct)
	{
		return false;
	}
	FEdGraphPinType Type;
	Type.PinCategory = UEdGraphSchema_K2::PC_Struct;
	Type.PinSubCategoryObject = Struct;
	Type.ContainerType = bArray ? EPinContainerType::Array : EPinContainerType::None;
	const bool bOk = FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, Type);
	if (bOk)
	{
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	return bOk;
}

// ---------------------------------------------------------------------------------------------------------------
// Building a Blueprint from nothing: types as text, functions, dispatchers, components, defaults, structs, enums
// ---------------------------------------------------------------------------------------------------------------
/** Loads /Path/Asset or /Path/Asset.Asset or /Script/Module.Name quietly. */
static UObject* KismoLoadPath(const FString& In)
{
	FString Path = In.TrimStartAndEnd();
	if (!Path.StartsWith(TEXT("/")))
	{
		return nullptr;
	}
	if (!Path.Contains(TEXT(".")))
	{
		Path += TEXT(".") + FPackageName::GetShortName(Path);
	}
	if (UObject* Found = StaticFindObject(UObject::StaticClass(), nullptr, *Path))
	{
		return Found;
	}
	FString Package = Path;
	int32 Dot = INDEX_NONE;
	if (Package.FindChar(TEXT('.'), Dot))
	{
		Package.LeftInline(Dot);
	}
	if (!Package.StartsWith(TEXT("/Script/")) && !FPackageName::DoesPackageExist(Package))
	{
		return nullptr;
	}
	return LoadObject<UObject>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
}

/** A class from a path, a Blueprint path or a short native name (Actor, StaticMeshComponent). */
static UClass* KismoClass(const FString& Spec)
{
	const FString Name = Spec.TrimStartAndEnd();
	if (Name.StartsWith(TEXT("/")))
	{
		UObject* Object = KismoLoadPath(Name);
		if (UBlueprint* Blueprint = Cast<UBlueprint>(Object))
		{
			return Blueprint->GeneratedClass;
		}
		if (UClass* Class = Cast<UClass>(Object))
		{
			return Class;
		}
		return Cast<UClass>(KismoLoadPath(Name + TEXT("_C")));
	}
	return FindFirstObject<UClass>(*Name, EFindFirstObjectOptions::NativeFirst);
}

template <typename T>
static T* KismoTypeObject(const FString& Spec)
{
	const FString Name = Spec.TrimStartAndEnd();
	if (Name.StartsWith(TEXT("/")))
	{
		return Cast<T>(KismoLoadPath(Name));
	}
	return FindFirstObject<T>(*Name, EFindFirstObjectOptions::NativeFirst);
}

/** "int", "string[]", "object:/Script/Engine.Actor", "struct:/Game/S_Item", "enum:ECollisionChannel", ... */
static bool KismoParseSingleType(const FString& InSpec, FEdGraphPinType& Out, FString& OutError)
{
	Out = FEdGraphPinType();
	FString Spec = InSpec.TrimStartAndEnd();
	if (Spec.EndsWith(TEXT("[]")))
	{
		Out.ContainerType = EPinContainerType::Array;
		Spec.LeftChopInline(2);
		Spec.TrimEndInline();
	}
	FString Kind = Spec.ToLower();
	FString Path;
	int32 Colon = INDEX_NONE;
	if (Spec.FindChar(TEXT(':'), Colon))
	{
		Kind = Spec.Left(Colon).TrimStartAndEnd().ToLower();
		Path = Spec.Mid(Colon + 1).TrimStartAndEnd();
	}
	if (Path.IsEmpty())
	{
		static const TMap<FString, TPair<FName, FName>> Basic = {
			{ TEXT("bool"), { UEdGraphSchema_K2::PC_Boolean, NAME_None } },
			{ TEXT("boolean"), { UEdGraphSchema_K2::PC_Boolean, NAME_None } },
			{ TEXT("int"), { UEdGraphSchema_K2::PC_Int, NAME_None } },
			{ TEXT("integer"), { UEdGraphSchema_K2::PC_Int, NAME_None } },
			{ TEXT("int64"), { UEdGraphSchema_K2::PC_Int64, NAME_None } },
			{ TEXT("byte"), { UEdGraphSchema_K2::PC_Byte, NAME_None } },
			{ TEXT("float"), { UEdGraphSchema_K2::PC_Real, UEdGraphSchema_K2::PC_Float } },
			{ TEXT("double"), { UEdGraphSchema_K2::PC_Real, UEdGraphSchema_K2::PC_Double } },
			{ TEXT("real"), { UEdGraphSchema_K2::PC_Real, UEdGraphSchema_K2::PC_Double } },
			{ TEXT("string"), { UEdGraphSchema_K2::PC_String, NAME_None } },
			{ TEXT("name"), { UEdGraphSchema_K2::PC_Name, NAME_None } },
			{ TEXT("text"), { UEdGraphSchema_K2::PC_Text, NAME_None } },
		};
		if (const TPair<FName, FName>* Found = Basic.Find(Kind))
		{
			Out.PinCategory = Found->Key;
			Out.PinSubCategory = Found->Value;
			return true;
		}
		UScriptStruct* Struct = nullptr;
		if (Kind == TEXT("vector")) { Struct = TBaseStructure<FVector>::Get(); }
		else if (Kind == TEXT("vector2d")) { Struct = TBaseStructure<FVector2D>::Get(); }
		else if (Kind == TEXT("rotator")) { Struct = TBaseStructure<FRotator>::Get(); }
		else if (Kind == TEXT("transform")) { Struct = TBaseStructure<FTransform>::Get(); }
		else if (Kind == TEXT("color")) { Struct = TBaseStructure<FColor>::Get(); }
		else if (Kind == TEXT("linearcolor")) { Struct = TBaseStructure<FLinearColor>::Get(); }
		if (Struct)
		{
			Out.PinCategory = UEdGraphSchema_K2::PC_Struct;
			Out.PinSubCategoryObject = Struct;
			return true;
		}
		OutError = FString::Printf(TEXT("unknown type %s (bool, int, int64, byte, float, double, string, name, text, vector, vector2d, rotator, transform, color, linearcolor, or object:/class:/softobject:/softclass:/interface:/struct:/enum: with a path; containers: type[], set<type>, map<key, value>)"), *InSpec);
		return false;
	}
	if (Kind == TEXT("struct"))
	{
		UScriptStruct* Struct = KismoTypeObject<UScriptStruct>(Path);
		if (!Struct)
		{
			OutError = FString::Printf(TEXT("struct %s not found"), *Path);
			return false;
		}
		Out.PinCategory = UEdGraphSchema_K2::PC_Struct;
		Out.PinSubCategoryObject = Struct;
		return true;
	}
	if (Kind == TEXT("enum"))
	{
		UEnum* Enum = KismoTypeObject<UEnum>(Path);
		if (!Enum)
		{
			OutError = FString::Printf(TEXT("enum %s not found"), *Path);
			return false;
		}
		Out.PinCategory = UEdGraphSchema_K2::PC_Byte;
		Out.PinSubCategoryObject = Enum;
		return true;
	}
	static const TMap<FString, FName> Refs = {
		{ TEXT("object"), UEdGraphSchema_K2::PC_Object },
		{ TEXT("class"), UEdGraphSchema_K2::PC_Class },
		{ TEXT("softobject"), UEdGraphSchema_K2::PC_SoftObject },
		{ TEXT("softclass"), UEdGraphSchema_K2::PC_SoftClass },
		{ TEXT("interface"), UEdGraphSchema_K2::PC_Interface },
	};
	const FName* Category = Refs.Find(Kind);
	if (!Category)
	{
		OutError = FString::Printf(TEXT("unknown type kind %s (object, class, softobject, softclass, interface, struct, enum)"), *Kind);
		return false;
	}
	UClass* Class = KismoClass(Path);
	if (!Class)
	{
		OutError = FString::Printf(TEXT("class %s not found"), *Path);
		return false;
	}
	Out.PinCategory = *Category;
	Out.PinSubCategoryObject = Class;
	return true;
}

/** A type with containers: "int[]", "set<name>", "map<name, struct:/Game/S_Item>" (no nesting, like Blueprints). */
static bool KismoParseType(const FString& InSpec, FEdGraphPinType& Out, FString& OutError)
{
	const FString Spec = InSpec.TrimStartAndEnd();
	const FString Lower = Spec.ToLower();
	const bool bSet = Lower.StartsWith(TEXT("set<"));
	const bool bMap = Lower.StartsWith(TEXT("map<"));
	if (!bSet && !bMap)
	{
		return KismoParseSingleType(Spec, Out, OutError);
	}
	if (!Spec.EndsWith(TEXT(">")))
	{
		OutError = FString::Printf(TEXT("%s: a %s type ends with >"), *Spec, bSet ? TEXT("set") : TEXT("map"));
		return false;
	}
	const FString Inner = Spec.Mid(4, Spec.Len() - 5).TrimStartAndEnd();
	if (Inner.Contains(TEXT("<")) || Inner.Contains(TEXT("[]")))
	{
		OutError = FString::Printf(TEXT("%s: Blueprints don't nest containers (no set, map or array inside a set or map)"), *Spec);
		return false;
	}
	FString KeySpec = Inner, ValueSpec;
	if (bMap && !Inner.Split(TEXT(","), &KeySpec, &ValueSpec))
	{
		OutError = FString::Printf(TEXT("%s: a map is map<key, value>"), *Spec);
		return false;
	}
	if (bSet && Inner.Contains(TEXT(",")))
	{
		OutError = FString::Printf(TEXT("%s: a set has one type, set<type>"), *Spec);
		return false;
	}
	if (!KismoParseSingleType(KeySpec, Out, OutError))
	{
		return false;
	}
	if (!FBlueprintEditorUtils::HasGetTypeHash(Out))
	{
		OutError = FString::Printf(TEXT("%s: %s can't be a %s (the editor needs a hashable type: not text, bool arrays or structs without a hash)"),
			*Spec, *KeySpec.TrimStartAndEnd(), bSet ? TEXT("set element") : TEXT("map key"));
		return false;
	}
	Out.ContainerType = bSet ? EPinContainerType::Set : EPinContainerType::Map;
	if (bMap)
	{
		FEdGraphPinType Value;
		if (!KismoParseSingleType(ValueSpec, Value, OutError))
		{
			return false;
		}
		Out.PinValueType = FEdGraphTerminalType::FromPinType(Value);
	}
	return true;
}

static FString KismoTypeText(const FEdGraphPinType& Type)
{
	return UEdGraphSchema_K2::TypeToText(Type).ToString();
}

/** "Name:type" -> name and type. */
static bool KismoParseParam(const FString& Param, FName& OutName, FEdGraphPinType& OutType, FString& OutError)
{
	FString Name, Type;
	if (!Param.Split(TEXT(":"), &Name, &Type) || Name.TrimStartAndEnd().IsEmpty())
	{
		OutError = FString::Printf(TEXT("parameter %s is not Name:type"), *Param);
		return false;
	}
	OutName = FName(*Name.TrimStartAndEnd());
	if (!KismoParseType(Type, OutType, OutError))
	{
		OutError = FString::Printf(TEXT("%s: %s"), *OutName.ToString(), *OutError);
		return false;
	}
	return true;
}

FString UKismoLibrary::AddVariable(UBlueprint* Blueprint, FName Name, const FString& Type, const FString& DefaultValue)
{
	if (!Blueprint || Name.IsNone())
	{
		return TEXT("Error: no Blueprint or name");
	}
	FEdGraphPinType PinType;
	FString Error;
	if (!KismoParseType(Type, PinType, Error))
	{
		return TEXT("Error: ") + Error;
	}
	const int32 Index = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name);
	if (Index != INDEX_NONE)
	{
		const FEdGraphPinType& Have = Blueprint->NewVariables[Index].VarType;
		if (Have == PinType)
		{
			return FString::Printf(TEXT("ok: %s exists"), *Name.ToString());
		}
		return FString::Printf(TEXT("Error: %s exists as %s, not %s"), *Name.ToString(), *KismoTypeText(Have), *KismoTypeText(PinType));
	}
	if (Blueprint->ParentClass && FindFProperty<FProperty>(Blueprint->ParentClass, Name))
	{
		return FString::Printf(TEXT("Error: the parent class %s already has a property %s; pick another name"), *Blueprint->ParentClass->GetName(), *Name.ToString());
	}
	if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, PinType, DefaultValue))
	{
		return FString::Printf(TEXT("Error: %s could not be added (name taken by a function, dispatcher or component?)"), *Name.ToString());
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: variable %s (%s)"), *Name.ToString(), *KismoTypeText(PinType));
}

FString UKismoLibrary::SetVariableOptions(UBlueprint* Blueprint, FName Name, const FString& OptionsJson)
{
	if (!Blueprint || Name.IsNone())
	{
		return TEXT("Error: no Blueprint or name");
	}
	const int32 Index = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name);
	if (Index == INDEX_NONE)
	{
		return FString::Printf(TEXT("Error: %s is not a variable of this Blueprint"), *Name.ToString());
	}
	TSharedPtr<FJsonObject> Options;
	if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(OptionsJson), Options) || !Options.IsValid())
	{
		return TEXT("Error: the options are not a JSON object");
	}
	static const TSet<FString> Known = {TEXT("category"), TEXT("tooltip"), TEXT("instance_editable"), TEXT("read_only"),
		TEXT("expose_on_spawn"), TEXT("private"), TEXT("replication"), TEXT("rep_notify"), TEXT("replication_condition")};
	for (const TPair<FString, TSharedPtr<FJsonValue>>& Pair : Options->Values)
	{
		if (!Known.Contains(Pair.Key))
		{
			return FString::Printf(TEXT("Error: %s: unknown option %s (known: category, tooltip, instance_editable, read_only, "
				"expose_on_spawn, private, replication, rep_notify, replication_condition)"), *Name.ToString(), *Pair.Key);
		}
	}
	// Check everything before changing anything
	FString Replication, RepNotify, Condition;
	Options->TryGetStringField(TEXT("replication"), Replication);
	Options->TryGetStringField(TEXT("rep_notify"), RepNotify);
	Options->TryGetStringField(TEXT("replication_condition"), Condition);
	Replication = Replication.ToLower();
	if (!Replication.IsEmpty() && Replication != TEXT("none") && Replication != TEXT("replicated") && Replication != TEXT("repnotify"))
	{
		return FString::Printf(TEXT("Error: %s: replication is none, replicated or repnotify, not %s"), *Name.ToString(), *Replication);
	}
	int64 ConditionValue = INDEX_NONE;
	if (!Condition.IsEmpty())
	{
		const UEnum* Enum = StaticEnum<ELifetimeCondition>();
		const FString Full = Condition.StartsWith(TEXT("COND_")) ? Condition : TEXT("COND_") + Condition;
		ConditionValue = Enum->GetValueByNameString(Full);
		if (ConditionValue == INDEX_NONE || Full == TEXT("COND_Max"))
		{
			return FString::Printf(TEXT("Error: %s: unknown replication_condition %s (e.g. None, InitialOnly, OwnerOnly, SkipOwner, "
				"SimulatedOnly, AutonomousOnly, Custom)"), *Name.ToString(), *Condition);
		}
	}
	const bool bWillReplicate = Replication == TEXT("replicated") || Replication == TEXT("repnotify") ||
		(Replication.IsEmpty() && (!RepNotify.IsEmpty() || (Blueprint->NewVariables[Index].PropertyFlags & CPF_Net)));
	if (ConditionValue != INDEX_NONE && ConditionValue != COND_None && !bWillReplicate)
	{
		return FString::Printf(TEXT("Error: %s: replication_condition needs replication (replicated or repnotify)"), *Name.ToString());
	}
	for (const TCHAR* Flag : {TEXT("instance_editable"), TEXT("read_only"), TEXT("expose_on_spawn"), TEXT("private")})
	{
		bool Dummy;
		if (Options->HasField(Flag) && !Options->TryGetBoolField(Flag, Dummy))
		{
			return FString::Printf(TEXT("Error: %s: %s is true or false"), *Name.ToString(), Flag);
		}
	}

	Blueprint->Modify();
	TArray<FString> Done;
	FString Text;
	if (Options->TryGetStringField(TEXT("category"), Text))
	{
		FBlueprintEditorUtils::SetBlueprintVariableCategory(Blueprint, Name, nullptr,
			Text.IsEmpty() ? UEdGraphSchema_K2::VR_DefaultCategory : FText::FromString(Text), /*bDontRecompile=*/true);
		Done.Add(TEXT("category"));
	}
	if (Options->TryGetStringField(TEXT("tooltip"), Text))
	{
		if (Text.IsEmpty())
		{
			FBlueprintEditorUtils::RemoveBlueprintVariableMetaData(Blueprint, Name, nullptr, FBlueprintMetadata::MD_Tooltip);
		}
		else
		{
			FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, Name, nullptr, FBlueprintMetadata::MD_Tooltip, Text);
		}
		Done.Add(TEXT("tooltip"));
	}
	bool Flag = false;
	if (Options->TryGetBoolField(TEXT("instance_editable"), Flag))
	{
		FBlueprintEditorUtils::SetBlueprintOnlyEditableFlag(Blueprint, Name, !Flag);
		Done.Add(TEXT("instance_editable"));
	}
	if (Options->TryGetBoolField(TEXT("read_only"), Flag))
	{
		FBlueprintEditorUtils::SetBlueprintPropertyReadOnlyFlag(Blueprint, Name, Flag);
		Done.Add(TEXT("read_only"));
	}
	for (const TPair<const TCHAR*, FName>& Meta : {TPair<const TCHAR*, FName>(TEXT("expose_on_spawn"), FBlueprintMetadata::MD_ExposeOnSpawn),
		TPair<const TCHAR*, FName>(TEXT("private"), FBlueprintMetadata::MD_Private)})
	{
		if (Options->TryGetBoolField(Meta.Key, Flag))
		{
			if (Flag)
			{
				FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, Name, nullptr, Meta.Value, TEXT("true"));
			}
			else
			{
				FBlueprintEditorUtils::RemoveBlueprintVariableMetaData(Blueprint, Name, nullptr, Meta.Value);
			}
			Done.Add(Meta.Key);
		}
	}
	// Replication as the details panel does it (FBlueprintVarActionDetails::OnChangeReplication)
	FBPVariableDescription& Var = Blueprint->NewVariables[Index];
	if (Replication == TEXT("repnotify") || (!RepNotify.IsEmpty() && Replication.IsEmpty()))
	{
		const FString Func = RepNotify.IsEmpty() ? TEXT("OnRep_") + Name.ToString() : RepNotify;
		if (!FindObject<UEdGraph>(Blueprint, *Func))
		{
			UEdGraph* Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, FName(*Func), UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
			FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, /*bIsUserCreated=*/false, nullptr);
		}
		Var.PropertyFlags |= CPF_Net | CPF_RepNotify;
		Var.RepNotifyFunc = FName(*Func);
		Done.Add(TEXT("repnotify ") + Func);
	}
	else if (Replication == TEXT("replicated"))
	{
		Var.PropertyFlags |= CPF_Net;
		Var.PropertyFlags &= ~CPF_RepNotify;
		Var.RepNotifyFunc = NAME_None;
		Done.Add(TEXT("replicated"));
	}
	else if (Replication == TEXT("none"))
	{
		Var.PropertyFlags &= ~(CPF_Net | CPF_RepNotify);
		Var.RepNotifyFunc = NAME_None;
		Var.ReplicationCondition = COND_None;
		Done.Add(TEXT("not replicated"));
	}
	if (ConditionValue != INDEX_NONE)
	{
		Var.ReplicationCondition = (ELifetimeCondition)ConditionValue;
		Done.Add(TEXT("condition ") + Condition);
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: %s %s"), *Name.ToString(), *FString::Join(Done, TEXT(", ")));
}

FString UKismoLibrary::ImplementInterface(UBlueprint* Blueprint, const FString& Interface)
{
	if (!Blueprint)
	{
		return TEXT("Error: no Blueprint");
	}
	if (Blueprint->BlueprintType == BPTYPE_Interface || Blueprint->BlueprintType == BPTYPE_MacroLibrary ||
		Blueprint->BlueprintType == BPTYPE_FunctionLibrary)
	{
		return TEXT("Error: only Blueprint classes implement interfaces (this is an interface, macro or function library)");
	}
	UClass* Class = KismoClass(Interface);
	if (!Class)
	{
		return FString::Printf(TEXT("Error: interface %s not found"), *Interface);
	}
	if (!Class->HasAnyClassFlags(CLASS_Interface) || Class == UInterface::StaticClass())
	{
		return FString::Printf(TEXT("Error: %s is not an interface"), *Class->GetPathName());
	}
	for (const FBPInterfaceDescription& Have : Blueprint->ImplementedInterfaces)
	{
		if (Have.Interface == Class)
		{
			return FString::Printf(TEXT("ok: %s implemented already"), *Class->GetName());
		}
	}
	if (Blueprint->ParentClass && Blueprint->ParentClass->ImplementsInterface(Class))
	{
		return FString::Printf(TEXT("ok: %s comes from the parent class %s"), *Class->GetName(), *Blueprint->ParentClass->GetName());
	}
	if (!FBlueprintEditorUtils::ImplementNewInterface(Blueprint, Class->GetClassPathName()))
	{
		return FString::Printf(TEXT("Error: %s could not be implemented (a function or variable with one of its function names?)"), *Class->GetName());
	}
	TArray<FString> Graphs;
	for (const FBPInterfaceDescription& Have : Blueprint->ImplementedInterfaces)
	{
		if (Have.Interface == Class)
		{
			for (UEdGraph* Graph : Have.Graphs)
			{
				if (Graph)
				{
					Graphs.Add(Graph->GetName());
				}
			}
		}
	}
	return FString::Printf(TEXT("ok: interface %s%s"), *Class->GetName(),
		Graphs.Num() ? *(TEXT(", function graphs ") + FString::Join(Graphs, TEXT(", "))) : TEXT(" (events only)"));
}

/** Adds the missing user pins ("Name:type") to an entry or result node. */
static bool KismoAddUserPins(UK2Node_EditablePinBase* Node, const TArray<FString>& Params, EEdGraphPinDirection Direction, TArray<FString>& OutAdded, FString& OutError)
{
	for (const FString& Param : Params)
	{
		FName Name;
		FEdGraphPinType Type;
		if (!KismoParseParam(Param, Name, Type, OutError))
		{
			return false;
		}
		if (Node->FindPin(Name, Direction))
		{
			continue;
		}
		Node->Modify();
		if (!Node->CreateUserDefinedPin(Name, Type, Direction, /*bUseUniqueName=*/false))
		{
			OutError = FString::Printf(TEXT("parameter %s could not be added"), *Name.ToString());
			return false;
		}
		OutAdded.Add(FString::Printf(TEXT("%s (%s)"), *Name.ToString(), *KismoTypeText(Type)));
	}
	return true;
}

template <typename T>
static T* KismoFirstNode(UEdGraph* Graph)
{
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (T* Found = Cast<T>(Node))
		{
			return Found;
		}
	}
	return nullptr;
}

FString UKismoLibrary::AddFunction(UBlueprint* Blueprint, FName Name, const TArray<FString>& Inputs, const TArray<FString>& Outputs, bool bPure)
{
	if (!Blueprint || Name.IsNone())
	{
		return TEXT("Error: no Blueprint or name");
	}
	const UEdGraphSchema_K2* K2 = GetDefault<UEdGraphSchema_K2>();
	UEdGraph* Graph = KismoFindGraph(Blueprint, Name);
	const bool bNew = Graph == nullptr;
	if (Graph && !Blueprint->FunctionGraphs.Contains(Graph))
	{
		return FString::Printf(TEXT("Error: %s is a graph but not a function"), *Name.ToString());
	}
	if (bNew)
	{
		if (FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, Name) != INDEX_NONE)
		{
			return FString::Printf(TEXT("Error: %s is a variable"), *Name.ToString());
		}
		Blueprint->Modify();
		Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, Name, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
		FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, /*bIsUserCreated=*/true, nullptr);
	}
	UK2Node_FunctionEntry* Entry = KismoFirstNode<UK2Node_FunctionEntry>(Graph);
	if (!Entry)
	{
		return TEXT("Error: the function has no entry node");
	}
	if (bPure && !(Entry->GetFunctionFlags() & FUNC_BlueprintPure))
	{
		K2->AddExtraFunctionFlags(Graph, FUNC_BlueprintPure);
	}
	TArray<FString> Added;
	FString Error;
	if (!KismoAddUserPins(Entry, Inputs, EGPD_Output, Added, Error))
	{
		return TEXT("Error: ") + Error;
	}
	if (Outputs.Num() > 0)
	{
		UK2Node_FunctionResult* Result = KismoFirstNode<UK2Node_FunctionResult>(Graph);
		if (!Result)
		{
			FGraphNodeCreator<UK2Node_FunctionResult> Creator(*Graph);
			Result = Creator.CreateNode();
			Result->FunctionReference = Entry->FunctionReference;
			Result->NodePosX = Entry->NodePosX + 400;
			Result->NodePosY = Entry->NodePosY;
			Creator.Finalize();
			UEdGraphPin* Then = K2->FindExecutionPin(*Entry, EGPD_Output);
			UEdGraphPin* Exec = K2->FindExecutionPin(*Result, EGPD_Input);
			if (Then && Exec && Then->LinkedTo.Num() == 0)
			{
				K2->TryCreateConnection(Then, Exec);
			}
		}
		if (!KismoAddUserPins(Result, Outputs, EGPD_Input, Added, Error))
		{
			return TEXT("Error: ") + Error;
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: function %s%s%s%s"), *Name.ToString(), bNew ? TEXT(" added") : TEXT(" exists"), bPure ? TEXT(", pure") : TEXT(""),
		Added.Num() ? *(TEXT(", new parameters: ") + FString::Join(Added, TEXT(", "))) : TEXT(""));
}

FString UKismoLibrary::AddEventDispatcher(UBlueprint* Blueprint, FName Name, const TArray<FString>& Params)
{
	if (!Blueprint || Name.IsNone())
	{
		return TEXT("Error: no Blueprint or name");
	}
	const UEdGraphSchema_K2* K2 = GetDefault<UEdGraphSchema_K2>();
	UEdGraph* Graph = nullptr;
	for (UEdGraph* Signature : Blueprint->DelegateSignatureGraphs)
	{
		if (Signature && Signature->GetFName() == Name)
		{
			Graph = Signature;
		}
	}
	const bool bNew = Graph == nullptr;
	if (bNew)
	{
		// Like + Event Dispatcher (FBlueprintEditor::OnAddNewDelegate)
		Blueprint->Modify();
		FEdGraphPinType DelegateType;
		DelegateType.PinCategory = UEdGraphSchema_K2::PC_MCDelegate;
		if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, Name, DelegateType))
		{
			return FString::Printf(TEXT("Error: %s could not be added (name taken?)"), *Name.ToString());
		}
		Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, Name, UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
		if (!Graph)
		{
			FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, Name);
			return FString::Printf(TEXT("Error: %s could not be added"), *Name.ToString());
		}
		Graph->bEditable = false;
		K2->CreateDefaultNodesForGraph(*Graph);
		K2->CreateFunctionGraphTerminators(*Graph, (UClass*)nullptr);
		K2->AddExtraFunctionFlags(Graph, (FUNC_BlueprintCallable | FUNC_BlueprintEvent | FUNC_Public));
		K2->MarkFunctionEntryAsEditable(Graph, true);
		Blueprint->DelegateSignatureGraphs.Add(Graph);
	}
	UK2Node_FunctionEntry* Entry = KismoFirstNode<UK2Node_FunctionEntry>(Graph);
	if (!Entry)
	{
		return TEXT("Error: the dispatcher has no signature node");
	}
	TArray<FString> Added;
	FString Error;
	if (!KismoAddUserPins(Entry, Params, EGPD_Output, Added, Error))
	{
		return TEXT("Error: ") + Error;
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: event dispatcher %s%s%s"), *Name.ToString(), bNew ? TEXT(" added") : TEXT(" exists"),
		Added.Num() ? *(TEXT(", new parameters: ") + FString::Join(Added, TEXT(", "))) : TEXT(""));
}

FString UKismoLibrary::AddComponent(UBlueprint* Blueprint, FName Name, const FString& ComponentClass, FName Parent)
{
	if (!Blueprint || Name.IsNone())
	{
		return TEXT("Error: no Blueprint or name");
	}
	USimpleConstructionScript* SCS = Blueprint->SimpleConstructionScript;
	if (!SCS)
	{
		return TEXT("Error: only actor Blueprints have components");
	}
	UClass* Class = KismoClass(ComponentClass);
	if (!Class || !Class->IsChildOf(UActorComponent::StaticClass()))
	{
		return FString::Printf(TEXT("Error: %s is not a component class"), *ComponentClass);
	}
	if (USCS_Node* Existing = SCS->FindSCSNode(Name))
	{
		if (Existing->ComponentTemplate && Existing->ComponentTemplate->GetClass() == Class)
		{
			return FString::Printf(TEXT("ok: %s exists"), *Name.ToString());
		}
		return FString::Printf(TEXT("Error: %s exists as %s"), *Name.ToString(), Existing->ComponentTemplate ? *Existing->ComponentTemplate->GetClass()->GetName() : TEXT("?"));
	}
	const bool bScene = Class->IsChildOf(USceneComponent::StaticClass());
	if (!Parent.IsNone() && !bScene)
	{
		return FString::Printf(TEXT("Error: %s is not a scene component, so it has no parent"), *Class->GetName());
	}
	Blueprint->Modify();
	SCS->Modify();
	USCS_Node* Node = SCS->CreateNode(Class, Name);
	if (!Node)
	{
		return FString::Printf(TEXT("Error: %s could not be created"), *Name.ToString());
	}
	FString Under;
	if (!Parent.IsNone())
	{
		if (USCS_Node* Own = SCS->FindSCSNode(Parent))
		{
			Own->AddChildNode(Node);
			Under = Parent.ToString();
		}
		else
		{
			// A component of a parent Blueprint, or of the native parent class (e.g. Mesh of a Character)
			TArray<const UBlueprintGeneratedClass*> Parents;
			UBlueprintGeneratedClass::GetGeneratedClassesHierarchy(Blueprint->ParentClass, Parents);
			for (const UBlueprintGeneratedClass* ParentClass : Parents)
			{
				if (USCS_Node* Inherited = ParentClass->SimpleConstructionScript ? ParentClass->SimpleConstructionScript->FindSCSNode(Parent) : nullptr)
				{
					Node->SetParent(Inherited);
					SCS->AddNode(Node);
					Under = Parent.ToString() + TEXT(" (inherited)");
					break;
				}
			}
			if (Under.IsEmpty() && Blueprint->ParentClass)
			{
				if (AActor* Defaults = Cast<AActor>(Blueprint->ParentClass->GetDefaultObject()))
				{
					for (UActorComponent* Component : Defaults->GetComponents())
					{
						USceneComponent* Scene = Cast<USceneComponent>(Component);
						if (Scene && Scene->GetFName() == Parent)
						{
							Node->SetParent(Scene);
							SCS->AddNode(Node);
							Under = Parent.ToString() + TEXT(" (native)");
							break;
						}
					}
				}
			}
			if (Under.IsEmpty())
			{
				return FString::Printf(TEXT("Error: no scene component %s in this Blueprint or its parents"), *Parent.ToString());
			}
		}
	}
	else
	{
		// Like + Add with nothing selected: scene components go under the Blueprint's own root
		USCS_Node* Root = nullptr;
		if (bScene)
		{
			for (USCS_Node* Candidate : SCS->GetRootNodes())
			{
				if (Candidate && Candidate->ParentComponentOrVariableName.IsNone() && Cast<USceneComponent>(Candidate->ComponentTemplate))
				{
					Root = Candidate;
					break;
				}
			}
		}
		if (Root)
		{
			Root->AddChildNode(Node);
			Under = Root->GetVariableName().ToString();
		}
		else
		{
			SCS->AddNode(Node);
			Under = bScene ? TEXT("root") : FString();
		}
	}
	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	return FString::Printf(TEXT("ok: component %s (%s) %s"), *Name.ToString(), *Class->GetName(),
		Under.IsEmpty() ? TEXT("on the actor (no transform, so no parent)") : *(TEXT("under ") + Under));
}

static FProperty* KismoFindProperty(UStruct* Struct, const FString& Name)
{
	if (FProperty* Found = FindFProperty<FProperty>(Struct, FName(*Name)))
	{
		return Found;
	}
	const FString Wanted = Name.Replace(TEXT(" "), TEXT(""));
	for (TFieldIterator<FProperty> It(Struct); It; ++It)
	{
		FProperty* Property = *It;
		if (Struct->GetAuthoredNameForField(Property).Replace(TEXT(" "), TEXT("")).Equals(Wanted, ESearchCase::IgnoreCase)
			|| Property->GetDisplayNameText().ToString().Replace(TEXT(" "), TEXT("")).Equals(Wanted, ESearchCase::IgnoreCase))
		{
			return Property;
		}
	}
	return nullptr;
}

/** Sets Object.Path (a path into structs) from editor text like the Details panel. Returns "ok: ..." or "Error: ...". */
static FString KismoSetProperty(UObject* Object, const FString& Path, const FString& Value)
{
	TArray<FString> Parts;
	Path.ParseIntoArray(Parts, TEXT("."));
	if (Parts.Num() == 0)
	{
		return TEXT("Error: no property");
	}
	UStruct* Struct = Object->GetClass();
	void* Container = Object;
	FProperty* Top = nullptr;
	FProperty* Property = nullptr;
	for (int32 i = 0; i < Parts.Num(); ++i)
	{
		Property = KismoFindProperty(Struct, Parts[i]);
		if (!Property)
		{
			TArray<FString> Names;
			for (TFieldIterator<FProperty> It(Struct); It && Names.Num() < 40; ++It)
			{
				if (It->HasAnyPropertyFlags(CPF_Edit))
				{
					Names.Add(Struct->GetAuthoredNameForField(*It));
				}
			}
			return FString::Printf(TEXT("Error: %s has no property %s (editable: %s)"), *Struct->GetName(), *Parts[i], *FString::Join(Names, TEXT(", ")));
		}
		if (i == 0)
		{
			Top = Property;
		}
		if (i < Parts.Num() - 1)
		{
			FStructProperty* StructProperty = CastField<FStructProperty>(Property);
			if (!StructProperty)
			{
				return FString::Printf(TEXT("Error: %s is not a struct"), *Parts[i]);
			}
			Container = StructProperty->ContainerPtrToValuePtr<void>(Container);
			Struct = StructProperty->Struct;
		}
	}
	// Text import reads "abc" as 0 for numbers and only knows the inner names of enum entries; check like the editor's boxes
	FString Checked = Value.TrimStartAndEnd();
	UEnum* Enum = nullptr;
	if (FByteProperty* ByteProperty = CastField<FByteProperty>(Property))
	{
		Enum = ByteProperty->Enum;
	}
	else if (FEnumProperty* EnumProperty = CastField<FEnumProperty>(Property))
	{
		Enum = EnumProperty->GetEnum();
	}
	if (Enum)
	{
		if (Enum->GetIndexByNameString(Checked) == INDEX_NONE)
		{
			int32 Found = INDEX_NONE;
			TArray<FString> Entries;
			for (int32 i = 0; i < Enum->NumEnums() - 1; ++i)
			{
				const FString Shown = Enum->GetDisplayNameTextByIndex(i).ToString();
				Entries.Add(Shown);
				if (Shown.Equals(Checked, ESearchCase::IgnoreCase))
				{
					Found = i;
				}
			}
			if (Found == INDEX_NONE)
			{
				return FString::Printf(TEXT("Error: %s takes one of %s"), *Path, *FString::Join(Entries, TEXT(", ")));
			}
			Checked = Enum->GetNameStringByIndex(Found);
		}
	}
	else if (CastField<FNumericProperty>(Property) && !Checked.IsNumeric())
	{
		return FString::Printf(TEXT("Error: %s takes a number, not %s"), *Path, *Value);
	}
	else if (CastField<FBoolProperty>(Property))
	{
		if (Checked.Equals(TEXT("true"), ESearchCase::IgnoreCase) || Checked == TEXT("1")) { Checked = TEXT("True"); }
		else if (Checked.Equals(TEXT("false"), ESearchCase::IgnoreCase) || Checked == TEXT("0")) { Checked = TEXT("False"); }
		else { return FString::Printf(TEXT("Error: %s takes true or false, not %s"), *Path, *Value); }
	}
	Object->Modify();
	Object->PreEditChange(Top);
	void* ValuePtr = Property->ContainerPtrToValuePtr<void>(Container);
	FStringOutputDevice Errors;
	const TCHAR* Rest = Property->ImportText_Direct(*Checked, ValuePtr, Object, PPF_None, &Errors);
	FPropertyChangedEvent Event(Top, EPropertyChangeType::ValueSet);
	Object->PostEditChangeProperty(Event);
	if (!Rest)
	{
		return FString::Printf(TEXT("Error: %s = %s refused%s%s"), *Path, *Value, Errors.IsEmpty() ? TEXT("") : TEXT(": "), *Errors.TrimStartAndEnd());
	}
	FString Stored;
	Property->ExportTextItem_Direct(Stored, ValuePtr, nullptr, Object, PPF_None);
	if (Enum && Enum->GetIndexByNameString(Stored) != INDEX_NONE)
	{
		Stored += TEXT(" (") + Enum->GetDisplayNameTextByIndex(Enum->GetIndexByNameString(Stored)).ToString() + TEXT(")");
	}
	return FString::Printf(TEXT("ok: %s = %s"), *Path, *Stored);
}

FString UKismoLibrary::SetDefault(UBlueprint* Blueprint, FName Component, const FString& Property, const FString& Value)
{
	if (!Blueprint)
	{
		return TEXT("Error: no Blueprint");
	}
	UObject* Target = nullptr;
	if (Component.IsNone())
	{
		// Class defaults; a new variable only exists on the class after a compile
		const FString First = Property.Contains(TEXT(".")) ? Property.Left(Property.Find(TEXT("."))) : Property;
		if (!Blueprint->GeneratedClass || !KismoFindProperty(Blueprint->GeneratedClass, First))
		{
			FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::SkipGarbageCollection);
		}
		Target = Blueprint->GeneratedClass ? Blueprint->GeneratedClass->GetDefaultObject() : nullptr;
		if (!Target)
		{
			return TEXT("Error: the Blueprint has no class (does it compile?)");
		}
	}
	else
	{
		USCS_Node* Node = Blueprint->SimpleConstructionScript ? Blueprint->SimpleConstructionScript->FindSCSNode(Component) : nullptr;
		if (Node)
		{
			Target = Node->ComponentTemplate;
		}
		else if (Blueprint->GeneratedClass)
		{
			// A native component of the parent class lives on the class defaults (like the Details panel edits it)
			if (AActor* Defaults = Cast<AActor>(Blueprint->GeneratedClass->GetDefaultObject()))
			{
				for (UActorComponent* Candidate : Defaults->GetComponents())
				{
					if (Candidate && Candidate->GetFName() == Component && Candidate->CreationMethod == EComponentCreationMethod::Native)
					{
						Target = Candidate;
					}
				}
			}
		}
		if (!Target)
		{
			return FString::Printf(TEXT("Error: no component %s of this Blueprint or its native parent (components of a parent Blueprint are not supported)"), *Component.ToString());
		}
	}
	const FString Result = KismoSetProperty(Target, Property, Value);
	if (Result.StartsWith(TEXT("ok")))
	{
		FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	}
	return Result;
}

/** The type as KismoParseType reads it back: "int", "struct:/Game/S_Item.S_Item[]", ... */
static FString KismoSingleTypeSpec(const FEdGraphPinType& Type);

static FString KismoTypeSpec(const FEdGraphPinType& Type)
{
	if (Type.ContainerType == EPinContainerType::Set || Type.ContainerType == EPinContainerType::Map)
	{
		FEdGraphPinType Key = Type;
		Key.ContainerType = EPinContainerType::None;
		Key.PinValueType = FEdGraphTerminalType();
		if (Type.ContainerType == EPinContainerType::Set)
		{
			return TEXT("set<") + KismoSingleTypeSpec(Key) + TEXT(">");
		}
		return TEXT("map<") + KismoSingleTypeSpec(Key) + TEXT(", ") +
			KismoSingleTypeSpec(FEdGraphPinType::GetPinTypeForTerminalType(Type.PinValueType)) + TEXT(">");
	}
	return KismoSingleTypeSpec(Type);
}

static FString KismoSingleTypeSpec(const FEdGraphPinType& Type)
{
	const FName C = Type.PinCategory;
	const UObject* Sub = Type.PinSubCategoryObject.Get();
	FString Spec;
	if (C == UEdGraphSchema_K2::PC_Boolean) { Spec = TEXT("bool"); }
	else if (C == UEdGraphSchema_K2::PC_Int) { Spec = TEXT("int"); }
	else if (C == UEdGraphSchema_K2::PC_Int64) { Spec = TEXT("int64"); }
	else if (C == UEdGraphSchema_K2::PC_Byte || C == UEdGraphSchema_K2::PC_Enum) { Spec = Sub ? TEXT("enum:") + Sub->GetPathName() : TEXT("byte"); }
	else if (C == UEdGraphSchema_K2::PC_Real) { Spec = Type.PinSubCategory == UEdGraphSchema_K2::PC_Float ? TEXT("float") : TEXT("double"); }
	else if (C == UEdGraphSchema_K2::PC_Float) { Spec = TEXT("float"); }
	else if (C == UEdGraphSchema_K2::PC_Double) { Spec = TEXT("double"); }
	else if (C == UEdGraphSchema_K2::PC_String) { Spec = TEXT("string"); }
	else if (C == UEdGraphSchema_K2::PC_Name) { Spec = TEXT("name"); }
	else if (C == UEdGraphSchema_K2::PC_Text) { Spec = TEXT("text"); }
	else if (C == UEdGraphSchema_K2::PC_Struct)
	{
		if (Sub == TBaseStructure<FVector>::Get()) { Spec = TEXT("vector"); }
		else if (Sub == TBaseStructure<FVector2D>::Get()) { Spec = TEXT("vector2d"); }
		else if (Sub == TBaseStructure<FRotator>::Get()) { Spec = TEXT("rotator"); }
		else if (Sub == TBaseStructure<FTransform>::Get()) { Spec = TEXT("transform"); }
		else if (Sub == TBaseStructure<FColor>::Get()) { Spec = TEXT("color"); }
		else if (Sub == TBaseStructure<FLinearColor>::Get()) { Spec = TEXT("linearcolor"); }
		else { Spec = TEXT("struct:") + (Sub ? Sub->GetPathName() : FString(TEXT("?"))); }
	}
	else
	{
		static const TMap<FName, FString> Refs = {
			{ UEdGraphSchema_K2::PC_Object, TEXT("object") },
			{ UEdGraphSchema_K2::PC_Class, TEXT("class") },
			{ UEdGraphSchema_K2::PC_SoftObject, TEXT("softobject") },
			{ UEdGraphSchema_K2::PC_SoftClass, TEXT("softclass") },
			{ UEdGraphSchema_K2::PC_Interface, TEXT("interface") },
		};
		const FString* Kind = Refs.Find(C);
		Spec = Kind ? *Kind + TEXT(":") + (Sub ? Sub->GetPathName() : FString(TEXT("?"))) : TEXT("unsupported:") + C.ToString();
	}
	if (Type.ContainerType == EPinContainerType::Array) { Spec += TEXT("[]"); }
	return Spec;
}

/** The user pins of an entry or result node as "Name:type". */
static TArray<TSharedPtr<FJsonValue>> KismoUserPins(UK2Node_EditablePinBase* Node)
{
	TArray<TSharedPtr<FJsonValue>> Out;
	if (Node)
	{
		for (const TSharedPtr<FUserPinInfo>& Pin : Node->UserDefinedPins)
		{
			if (Pin.IsValid())
			{
				Out.Add(MakeShared<FJsonValueString>(Pin->PinName.ToString() + TEXT(":") + KismoTypeSpec(Pin->PinType)));
			}
		}
	}
	return Out;
}

/** Whether a property is one a job can set: edited in the Details panel, not a subobject. */
static bool KismoExportable(const FProperty* Property)
{
	return Property->HasAnyPropertyFlags(CPF_Edit)
		&& !Property->HasAnyPropertyFlags(CPF_Transient | CPF_EditConst | CPF_DisableEditOnTemplate | CPF_Deprecated | CPF_InstancedReference | CPF_ContainsInstancedReference);
}

/** The editable properties of Object that differ from Base (same class or a parent), as text. */
static TSharedPtr<FJsonObject> KismoChanged(UObject* Object, UObject* Base, UClass* Within)
{
	TSharedPtr<FJsonObject> Out = MakeShared<FJsonObject>();
	if (!Object || !Base)
	{
		return Out;
	}
	for (TFieldIterator<FProperty> It(Within); It; ++It)
	{
		FProperty* Property = *It;
		if (!KismoExportable(Property) || Property->Identical_InContainer(Object, Base, 0, PPF_None))
		{
			continue;
		}
		FString Value;
		Property->ExportTextItem_InContainer(Value, Object, nullptr, Object, PPF_None);
		Out->SetStringField(Within->GetAuthoredNameForField(Property), Value);
	}
	return Out;
}

FString UKismoLibrary::ExportMembers(UBlueprint* Blueprint)
{
	if (!Blueprint)
	{
		return TEXT("Error: no Blueprint");
	}
	if (!Blueprint->GeneratedClass || Blueprint->Status == BS_Dirty || Blueprint->Status == BS_Unknown)
	{
		FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::SkipGarbageCollection);
	}
	UClass* Class = Blueprint->GeneratedClass;
	UObject* Defaults = Class ? Class->GetDefaultObject() : nullptr;
	UClass* Super = Class ? Class->GetSuperClass() : nullptr;
	TSharedPtr<FJsonObject> Root = MakeShared<FJsonObject>();
	Root->SetStringField(TEXT("asset"), Blueprint->GetOutermost()->GetName());
	if (Blueprint->BlueprintType == BPTYPE_Interface)
	{
		Root->SetStringField(TEXT("create"), TEXT("interface"));
	}
	else if (Blueprint->ParentClass)
	{
		Root->SetStringField(TEXT("create"), Blueprint->ParentClass->GetPathName());
	}
	TArray<TSharedPtr<FJsonValue>> Interfaces;
	for (const FBPInterfaceDescription& Have : Blueprint->ImplementedInterfaces)
	{
		if (Have.Interface)
		{
			Interfaces.Add(MakeShared<FJsonValueString>(Have.Interface->GetPathName()));
		}
	}
	if (Interfaces.Num())
	{
		Root->SetArrayField(TEXT("interfaces"), Interfaces);
	}
	if (UAnimBlueprint* Anim = Cast<UAnimBlueprint>(Blueprint))
	{
		if (Anim->TargetSkeleton)
		{
			Root->SetStringField(TEXT("skeleton"), Anim->TargetSkeleton->GetPathName());
		}
	}

	TArray<TSharedPtr<FJsonValue>> Variables;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		if (Var.VarType.PinCategory == UEdGraphSchema_K2::PC_MCDelegate)
		{
			continue;  // an event dispatcher: listed under dispatchers
		}
		TSharedPtr<FJsonObject> V = MakeShared<FJsonObject>();
		V->SetStringField(TEXT("name"), Var.VarName.ToString());
		V->SetStringField(TEXT("type"), KismoTypeSpec(Var.VarType));
		// Details-panel options, only where they differ from a new variable's
		const FString CategoryText = Var.Category.ToString();
		const FString* CategorySource = FTextInspector::GetSourceString(Var.Category);
		const bool bDefaultCategory = Var.Category.EqualTo(UEdGraphSchema_K2::VR_DefaultCategory) ||
			(CategorySource && *CategorySource == TEXT("Default") && FTextInspector::GetNamespace(Var.Category).Get(FString()) == TEXT("KismetSchema"));
		if (!CategoryText.IsEmpty() && !bDefaultCategory && CategoryText != Blueprint->GetName())
		{
			V->SetStringField(TEXT("category"), CategoryText);
		}
		if (Var.HasMetaData(FBlueprintMetadata::MD_Tooltip) && !Var.GetMetaData(FBlueprintMetadata::MD_Tooltip).IsEmpty())
		{
			V->SetStringField(TEXT("tooltip"), Var.GetMetaData(FBlueprintMetadata::MD_Tooltip));
		}
		if (!(Var.PropertyFlags & CPF_DisableEditOnInstance))
		{
			V->SetBoolField(TEXT("instance_editable"), true);
		}
		if (Var.PropertyFlags & CPF_BlueprintReadOnly)
		{
			V->SetBoolField(TEXT("read_only"), true);
		}
		if (Var.HasMetaData(FBlueprintMetadata::MD_ExposeOnSpawn) && Var.GetMetaData(FBlueprintMetadata::MD_ExposeOnSpawn) == TEXT("true"))
		{
			V->SetBoolField(TEXT("expose_on_spawn"), true);
		}
		if (Var.HasMetaData(FBlueprintMetadata::MD_Private) && Var.GetMetaData(FBlueprintMetadata::MD_Private) == TEXT("true"))
		{
			V->SetBoolField(TEXT("private"), true);
		}
		if (Var.PropertyFlags & CPF_Net)
		{
			const bool bNotify = (Var.PropertyFlags & CPF_RepNotify) && !Var.RepNotifyFunc.IsNone();
			V->SetStringField(TEXT("replication"), bNotify ? TEXT("repnotify") : TEXT("replicated"));
			if (bNotify && Var.RepNotifyFunc.ToString() != TEXT("OnRep_") + Var.VarName.ToString())
			{
				V->SetStringField(TEXT("rep_notify"), Var.RepNotifyFunc.ToString());
			}
			if (Var.ReplicationCondition != COND_None)
			{
				V->SetStringField(TEXT("replication_condition"),
					StaticEnum<ELifetimeCondition>()->GetNameStringByValue(Var.ReplicationCondition).RightChop(5));
			}
		}
		FProperty* Property = Class ? FindFProperty<FProperty>(Class, Var.VarName) : nullptr;
		if (Property && Defaults)
		{
			const void* Value = Property->ContainerPtrToValuePtr<void>(Defaults);
			if (!Property->Identical(Value, nullptr, PPF_None))
			{
				FString Text;
				Property->ExportTextItem_Direct(Text, Value, nullptr, Defaults, PPF_None);
				V->SetStringField(TEXT("default"), Text);
			}
		}
		Variables.Add(MakeShared<FJsonValueObject>(V));
	}
	Root->SetArrayField(TEXT("variables"), Variables);

	TArray<TSharedPtr<FJsonValue>> Functions;
	for (UEdGraph* Graph : Blueprint->FunctionGraphs)
	{
		if (!Graph || Graph->GetFName() == UEdGraphSchema_K2::FN_UserConstructionScript)
		{
			continue;
		}
		if (Blueprint->ParentClass && Blueprint->ParentClass->FindFunctionByName(Graph->GetFName()))
		{
			continue;  // an override of a parent function: its graph text carries it
		}
		UK2Node_FunctionEntry* Entry = KismoFirstNode<UK2Node_FunctionEntry>(Graph);
		TSharedPtr<FJsonObject> F = MakeShared<FJsonObject>();
		F->SetStringField(TEXT("name"), Graph->GetName());
		F->SetArrayField(TEXT("inputs"), KismoUserPins(Entry));
		F->SetArrayField(TEXT("outputs"), KismoUserPins(KismoFirstNode<UK2Node_FunctionResult>(Graph)));
		if (Entry && (Entry->GetFunctionFlags() & FUNC_BlueprintPure))
		{
			F->SetBoolField(TEXT("pure"), true);
		}
		Functions.Add(MakeShared<FJsonValueObject>(F));
	}
	Root->SetArrayField(TEXT("functions"), Functions);

	TArray<TSharedPtr<FJsonValue>> Dispatchers;
	for (UEdGraph* Graph : Blueprint->DelegateSignatureGraphs)
	{
		if (Graph)
		{
			TSharedPtr<FJsonObject> D = MakeShared<FJsonObject>();
			D->SetStringField(TEXT("name"), Graph->GetName());
			D->SetArrayField(TEXT("params"), KismoUserPins(KismoFirstNode<UK2Node_FunctionEntry>(Graph)));
			Dispatchers.Add(MakeShared<FJsonValueObject>(D));
		}
	}
	Root->SetArrayField(TEXT("dispatchers"), Dispatchers);

	TArray<TSharedPtr<FJsonValue>> Components;
	// Settings of native components first, so own components can sit under them
	if (AActor* Actor = Cast<AActor>(Defaults))
	{
		for (UActorComponent* Component : Actor->GetComponents())
		{
			if (Component && Component->CreationMethod == EComponentCreationMethod::Native && Component->GetArchetype())
			{
				TSharedPtr<FJsonObject> Set = KismoChanged(Component, Component->GetArchetype(), Component->GetClass());
				if (Set->Values.Num() > 0)
				{
					TSharedPtr<FJsonObject> C = MakeShared<FJsonObject>();
					C->SetStringField(TEXT("name"), Component->GetName());
					C->SetObjectField(TEXT("set"), Set);
					Components.Add(MakeShared<FJsonValueObject>(C));
				}
			}
		}
	}
	if (USimpleConstructionScript* SCS = Blueprint->SimpleConstructionScript)
	{
		USCS_Node* DefaultRoot = SCS->GetDefaultSceneRootNode();
		TArray<USCS_Node*> Stack;
		for (int32 i = SCS->GetRootNodes().Num() - 1; i >= 0; --i)
		{
			Stack.Add(SCS->GetRootNodes()[i]);
		}
		while (Stack.Num() > 0)  // parents before children, in the panel's order
		{
			USCS_Node* Node = Stack.Pop();
			for (int32 i = Node->GetChildNodes().Num() - 1; i >= 0; --i)
			{
				Stack.Add(Node->GetChildNodes()[i]);
			}
			if (Node == DefaultRoot || !Node->ComponentTemplate)
			{
				continue;
			}
			TSharedPtr<FJsonObject> C = MakeShared<FJsonObject>();
			C->SetStringField(TEXT("name"), Node->GetVariableName().ToString());
			C->SetStringField(TEXT("class"), Node->ComponentTemplate->GetClass()->GetPathName());
			USCS_Node* Parent = SCS->FindParentNode(Node);
			if (Parent && Parent != DefaultRoot)
			{
				C->SetStringField(TEXT("parent"), Parent->GetVariableName().ToString());
			}
			else if (!Parent && Node->ParentComponentOrVariableName != NAME_None)
			{
				C->SetStringField(TEXT("parent"), Node->ParentComponentOrVariableName.ToString());
			}
			UObject* Template = Node->ComponentTemplate;
			TSharedPtr<FJsonObject> Set = KismoChanged(Template, Template->GetClass()->GetDefaultObject(), Template->GetClass());
			if (Set->Values.Num() > 0)
			{
				C->SetObjectField(TEXT("set"), Set);
			}
			Components.Add(MakeShared<FJsonValueObject>(C));
		}
	}
	Root->SetArrayField(TEXT("components"), Components);

	if (Super && Defaults)
	{
		Root->SetObjectField(TEXT("defaults"), KismoChanged(Defaults, Super->GetDefaultObject(), Super));
	}

	FString Json;
	TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Json);
	FJsonSerializer::Serialize(Root.ToSharedRef(), Writer);
	return Json;
}

/** /Game/Dir/Name or /Game/Dir/Name.Name -> package and asset name. */
static bool KismoSplitAssetPath(const FString& In, FString& OutPackage, FString& OutName)
{
	const FString Path = In.TrimStartAndEnd();
	if (!Path.Split(TEXT("."), &OutPackage, &OutName))
	{
		OutPackage = Path;
		OutName = FPackageName::GetShortName(Path);
	}
	return OutPackage.StartsWith(TEXT("/")) && !OutName.IsEmpty() && FPackageName::IsValidLongPackageName(OutPackage);
}

/** Loads the asset, or creates its package if there is none. OutExisting is set when something is there already. */
template <typename T>
static T* KismoFindAsset(const FString& Package, const FString& Name, UObject*& OutExisting)
{
	OutExisting = KismoLoadPath(Package + TEXT(".") + Name);
	return Cast<T>(OutExisting);
}

FString UKismoLibrary::CreateStruct(const FString& AssetPath, const TArray<FString>& Fields)
{
	FString Package, Name;
	if (!KismoSplitAssetPath(AssetPath, Package, Name))
	{
		return FString::Printf(TEXT("Error: %s is not an asset path like /Game/Data/S_Item"), *AssetPath);
	}
	UObject* Existing = nullptr;
	UUserDefinedStruct* Struct = KismoFindAsset<UUserDefinedStruct>(Package, Name, Existing);
	if (Existing && !Struct)
	{
		return FString::Printf(TEXT("Error: %s exists and is a %s"), *AssetPath, *Existing->GetClass()->GetName());
	}
	const bool bNew = Struct == nullptr;
	TArray<FGuid> Placeholders;
	if (bNew)
	{
		UPackage* Outer = CreatePackage(*Package);
		Struct = FStructureEditorUtils::CreateUserDefinedStruct(Outer, FName(*Name), RF_Public | RF_Standalone | RF_Transactional);
		if (!Struct)
		{
			return TEXT("Error: the struct could not be created");
		}
		FAssetRegistryModule::AssetCreated(Struct);
		for (const FStructVariableDescription& Var : FStructureEditorUtils::GetVarDesc(Struct))
		{
			Placeholders.Add(Var.VarGuid);  // the editor starts a struct with one bool; it goes once ours are in
		}
	}
	TArray<FString> Added;
	for (const FString& Field : Fields)
	{
		FName FieldName;
		FEdGraphPinType Type;
		FString Error;
		if (!KismoParseParam(Field, FieldName, Type, Error))
		{
			return TEXT("Error: ") + Error;
		}
		bool bHave = false;
		for (const FStructVariableDescription& Var : FStructureEditorUtils::GetVarDesc(Struct))
		{
			if (Var.FriendlyName.Equals(FieldName.ToString(), ESearchCase::IgnoreCase))
			{
				bHave = true;
			}
		}
		if (bHave)
		{
			continue;
		}
		if (!FStructureEditorUtils::AddVariable(Struct, Type))
		{
			return FString::Printf(TEXT("Error: field %s could not be added"), *FieldName.ToString());
		}
		const FGuid Guid = FStructureEditorUtils::GetVarDesc(Struct).Last().VarGuid;
		FStructureEditorUtils::RenameVariable(Struct, Guid, FieldName.ToString());
		Added.Add(FString::Printf(TEXT("%s (%s)"), *FieldName.ToString(), *KismoTypeText(Type)));
	}
	if (Added.Num() > 0)
	{
		for (const FGuid& Guid : Placeholders)
		{
			FStructureEditorUtils::RemoveVariable(Struct, Guid);
		}
	}
	Struct->MarkPackageDirty();
	return FString::Printf(TEXT("ok: struct %s%s%s"), *AssetPath, bNew ? TEXT(" created") : TEXT(" exists"),
		Added.Num() ? *(TEXT(", new fields: ") + FString::Join(Added, TEXT(", "))) : TEXT(""));
}

FString UKismoLibrary::CreateEnum(const FString& AssetPath, const TArray<FString>& Entries)
{
	FString Package, Name;
	if (!KismoSplitAssetPath(AssetPath, Package, Name))
	{
		return FString::Printf(TEXT("Error: %s is not an asset path like /Game/Data/E_State"), *AssetPath);
	}
	UObject* Existing = nullptr;
	UUserDefinedEnum* Enum = KismoFindAsset<UUserDefinedEnum>(Package, Name, Existing);
	if (Existing && !Enum)
	{
		return FString::Printf(TEXT("Error: %s exists and is a %s"), *AssetPath, *Existing->GetClass()->GetName());
	}
	const bool bNew = Enum == nullptr;
	if (bNew)
	{
		UPackage* Outer = CreatePackage(*Package);
		Enum = Cast<UUserDefinedEnum>(FEnumEditorUtils::CreateUserDefinedEnum(Outer, FName(*Name), RF_Public | RF_Standalone | RF_Transactional));
		if (!Enum)
		{
			return TEXT("Error: the enum could not be created");
		}
		FAssetRegistryModule::AssetCreated(Enum);
	}
	TArray<FString> Added;
	for (const FString& Raw : Entries)
	{
		const FString Entry = Raw.TrimStartAndEnd();
		if (Entry.IsEmpty())
		{
			continue;
		}
		bool bHave = false;
		for (int32 i = 0; i < Enum->NumEnums() - 1; ++i)
		{
			if (Enum->GetDisplayNameTextByIndex(i).ToString().Equals(Entry, ESearchCase::IgnoreCase))
			{
				bHave = true;
			}
		}
		if (bHave)
		{
			continue;
		}
		FEnumEditorUtils::AddNewEnumeratorForUserDefinedEnum(Enum);
		const int32 Index = Enum->NumEnums() - 2;  // the new one, before _MAX
		if (!FEnumEditorUtils::SetEnumeratorDisplayName(Enum, Index, FText::FromString(Entry)))
		{
			FEnumEditorUtils::RemoveEnumeratorFromUserDefinedEnum(Enum, Index);
			return FString::Printf(TEXT("Error: %s is not a valid entry name"), *Entry);
		}
		Added.Add(Entry);
	}
	Enum->MarkPackageDirty();
	return FString::Printf(TEXT("ok: enum %s%s%s"), *AssetPath, bNew ? TEXT(" created") : TEXT(" exists"),
		Added.Num() ? *(TEXT(", new entries: ") + FString::Join(Added, TEXT(", "))) : TEXT(""));
}

// ---------------------------------------------------------------------------------------------------------------
// Patching a graph: add nodes, wire and unwire pins, delete nodes, type values into pins
// ---------------------------------------------------------------------------------------------------------------
static FString KismoPinNames(UEdGraphNode* Node)
{
	TArray<FString> Names;
	for (UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin && !Pin->bHidden)
		{
			Names.Add(Pin->PinName.ToString());
		}
	}
	return FString::Join(Names, TEXT(", "));
}

/** Finds Graph and Node, or fills OutError. */
static UEdGraphNode* KismoFindNodeIn(UObject* Asset, FName GraphName, FName NodeName, UEdGraph*& OutGraph, FString& OutError)
{
	OutGraph = KismoGraph(Asset, GraphName);
	if (!OutGraph)
	{
		OutError = FString::Printf(TEXT("Error: no graph %s"), *GraphName.ToString());
		return nullptr;
	}
	UEdGraphNode* Node = KismoFindNode(OutGraph, NodeName);
	if (!Node)
	{
		OutError = FString::Printf(TEXT("Error: no node %s in %s"), *NodeName.ToString(), *GraphName.ToString());
	}
	return Node;
}

/** Finds Graph, Node and Pin, or fills OutError. */
static UEdGraphPin* KismoFindPin(UObject* Asset, FName GraphName, FName NodeName, FName PinName, UEdGraph*& OutGraph, FString& OutError)
{
	UEdGraphNode* Node = KismoFindNodeIn(Asset, GraphName, NodeName, OutGraph, OutError);
	if (!Node)
	{
		return nullptr;
	}
	UEdGraphPin* Pin = KismoFindPinByName(Node, PinName.ToString());
	if (!Pin)
	{
		// Also accept the name the editor shows (e.g. "Target" for "self", "In String" for "InString")
		for (UEdGraphPin* Candidate : Node->Pins)
		{
			if (Candidate && Candidate->GetDisplayName().ToString().Replace(TEXT(" "), TEXT("")).Equals(PinName.ToString().Replace(TEXT(" "), TEXT("")), ESearchCase::IgnoreCase))
			{
				Pin = Candidate;
				break;
			}
		}
	}
	if (!Pin)
	{
		OutError = FString::Printf(TEXT("Error: node %s has no pin %s (pins: %s)"), *NodeName.ToString(), *PinName.ToString(), *KismoPinNames(Node));
	}
	return Pin;
}

int32 UKismoLibrary::AddGraphNodes(UObject* Asset, FName GraphName, const FString& Text, TArray<FString>& OutImported)
{
	OutImported.Reset();
	UEdGraph* Graph = KismoGraph(Asset, GraphName);
	if (!Graph)
	{
		return -1;
	}
	Asset->Modify();
	Graph->Modify();
	TSet<UEdGraphNode*> Pasted;
	FEdGraphUtilities::ImportNodesFromText(Graph, Text, Pasted);
	KismoAfterPaste(Asset, Graph, Pasted);
	for (UEdGraphNode* Node : Pasted)
	{
		if (Node)
		{
			Node->CreateNewGuid();
			OutImported.Add(Node->GetName());
		}
	}
	KismoTouched(Asset, true);
	return Pasted.Num();
}

TArray<FString> UKismoLibrary::ListGraphNodes(UObject* Asset, FName GraphName)
{
	TArray<FString> Names;
	if (UEdGraph* Graph = KismoGraph(Asset, GraphName))
	{
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node)
			{
				Names.Add(Node->GetName());
			}
		}
	}
	return Names;
}

FString UKismoLibrary::LinkPins(UObject* Asset, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* A = KismoFindPin(Asset, GraphName, NodeA, PinA, Graph, Error);
	if (!A)
	{
		return Error;
	}
	UEdGraphPin* B = KismoFindPin(Asset, GraphName, NodeB, PinB, Graph, Error);
	if (!B)
	{
		return Error;
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	const FPinConnectionResponse Response = Schema->CanCreateConnection(A, B);
	if (Response.Response == CONNECT_RESPONSE_DISALLOW)
	{
		return FString::Printf(TEXT("Error: %s.%s -> %s.%s refused: %s"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString(), *Response.Message.ToString());
	}
	Asset->Modify();
	Graph->Modify();
	if (!Schema->TryCreateConnection(A, B))
	{
		return FString::Printf(TEXT("Error: %s.%s -> %s.%s not connected"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString());
	}
	KismoTouched(Asset, false);
	const FString Note = Response.Message.IsEmpty() ? FString() : FString::Printf(TEXT(" (%s)"), *Response.Message.ToString());
	return FString::Printf(TEXT("ok: %s.%s -> %s.%s%s"), *NodeA.ToString(), *PinA.ToString(), *NodeB.ToString(), *PinB.ToString(), *Note);
}

FString UKismoLibrary::UnlinkPins(UObject* Asset, FName GraphName, FName NodeA, FName PinA, FName NodeB, FName PinB)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* A = KismoFindPin(Asset, GraphName, NodeA, PinA, Graph, Error);
	if (!A)
	{
		return Error;
	}
	UEdGraphPin* B = nullptr;
	if (!NodeB.IsNone())
	{
		B = KismoFindPin(Asset, GraphName, NodeB, PinB, Graph, Error);
		if (!B)
		{
			return Error;
		}
	}
	Asset->Modify();
	Graph->Modify();
	const UEdGraphSchema* Schema = Graph->GetSchema();
	int32 Broken = 0;
	if (B)
	{
		if (A->LinkedTo.Contains(B))
		{
			Schema->BreakSinglePinLink(A, B);
			Broken = 1;
		}
	}
	else
	{
		Broken = A->LinkedTo.Num();
		Schema->BreakPinLinks(*A, true);
	}
	KismoTouched(Asset, false);
	return FString::Printf(TEXT("ok: %d links broken"), Broken);
}

FString UKismoLibrary::RemoveGraphNode(UObject* Asset, FName GraphName, FName NodeName)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphNode* Node = KismoFindNodeIn(Asset, GraphName, NodeName, Graph, Error);
	if (!Node)
	{
		return Error;
	}
	if (!Node->CanUserDeleteNode())
	{
		return FString::Printf(TEXT("Error: %s can't be deleted (the editor doesn't allow it either)"), *NodeName.ToString());
	}
	Asset->Modify();
	Graph->Modify();
	KismoDeleteNode(Asset, Node);
	KismoTouched(Asset, true);
	return FString::Printf(TEXT("ok: %s removed"), *NodeName.ToString());
}

FString UKismoLibrary::SetPinDefault(UObject* Asset, FName GraphName, FName NodeName, FName PinName, const FString& Value)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphPin* Pin = KismoFindPin(Asset, GraphName, NodeName, PinName, Graph, Error);
	if (!Pin)
	{
		return Error;
	}
	if (Pin->Direction != EGPD_Input)
	{
		return FString::Printf(TEXT("Error: %s.%s is an output pin"), *NodeName.ToString(), *PinName.ToString());
	}
	if (Pin->LinkedTo.Num() > 0)
	{
		return FString::Printf(TEXT("Error: %s.%s is wired, so a typed value has no effect (unlink it first)"), *NodeName.ToString(), *PinName.ToString());
	}
	const UEdGraphSchema* Schema = Graph->GetSchema();
	const FName Category = Pin->PinType.PinCategory;
	FString Checked = Value;
	// The graph's own check lets anything through for bools and numbers; the editor's input boxes don't
	if (Pin->PinType.ContainerType == EPinContainerType::None)
	{
		if (Category == UEdGraphSchema_K2::PC_Boolean)
		{
			if (Value.Equals(TEXT("true"), ESearchCase::IgnoreCase) || Value == TEXT("1")) { Checked = TEXT("true"); }
			else if (Value.Equals(TEXT("false"), ESearchCase::IgnoreCase) || Value == TEXT("0")) { Checked = TEXT("false"); }
			else { return FString::Printf(TEXT("Error: %s.%s takes true or false, not %s"), *NodeName.ToString(), *PinName.ToString(), *Value); }
		}
		else if ((Category == UEdGraphSchema_K2::PC_Int || Category == UEdGraphSchema_K2::PC_Int64 || Category == UEdGraphSchema_K2::PC_Real
			|| (Category == UEdGraphSchema_K2::PC_Byte && !Pin->PinType.PinSubCategoryObject.IsValid())) && !Value.IsNumeric())
		{
			return FString::Printf(TEXT("Error: %s.%s takes a number, not %s"), *NodeName.ToString(), *PinName.ToString(), *Value);
		}
		else if (UEnum* Enum = Cast<UEnum>(Pin->PinType.PinSubCategoryObject.Get()))
		{
			if (Enum->GetIndexByNameString(Value) == INDEX_NONE)
			{
				// User enums store NewEnumerator0..N; accept the names the editor shows
				int32 Found = INDEX_NONE;
				TArray<FString> Entries;
				for (int32 i = 0; i < Enum->NumEnums() - 1; ++i)
				{
					const FString Shown = Enum->GetDisplayNameTextByIndex(i).ToString();
					Entries.Add(Shown);
					if (Shown.Equals(Value, ESearchCase::IgnoreCase))
					{
						Found = i;
					}
				}
				if (Found == INDEX_NONE)
				{
					return FString::Printf(TEXT("Error: %s.%s takes one of %s"), *NodeName.ToString(), *PinName.ToString(), *FString::Join(Entries, TEXT(", ")));
				}
				Checked = Enum->GetNameStringByIndex(Found);
			}
		}
	}
	UObject* Object = nullptr;
	FText Text;
	FString Plain;
	if (Category == UEdGraphSchema_K2::PC_Object || Category == UEdGraphSchema_K2::PC_Class
		|| Category == UEdGraphSchema_K2::PC_SoftObject || Category == UEdGraphSchema_K2::PC_SoftClass
		|| Category == UEdGraphSchema_K2::PC_Interface)
	{
		if (!Value.IsEmpty() && !Value.Equals(TEXT("None")))
		{
			Object = LoadObject<UObject>(nullptr, *Value);
			if (!Object)
			{
				return FString::Printf(TEXT("Error: %s not found"), *Value);
			}
		}
	}
	else if (Category == UEdGraphSchema_K2::PC_Text)
	{
		Text = FText::FromString(Value);
	}
	else
	{
		Plain = Checked;
	}
	const FString Invalid = Schema->IsPinDefaultValid(Pin, Plain, Object, Text);
	if (!Invalid.IsEmpty())
	{
		return FString::Printf(TEXT("Error: %s.%s = %s refused: %s"), *NodeName.ToString(), *PinName.ToString(), *Value, *Invalid);
	}
	Asset->Modify();
	Graph->Modify();
	if (Object || Category == UEdGraphSchema_K2::PC_Object || Category == UEdGraphSchema_K2::PC_Class
		|| Category == UEdGraphSchema_K2::PC_SoftObject || Category == UEdGraphSchema_K2::PC_SoftClass
		|| Category == UEdGraphSchema_K2::PC_Interface)
	{
		Schema->TrySetDefaultObject(*Pin, Object);
	}
	else if (Category == UEdGraphSchema_K2::PC_Text)
	{
		Schema->TrySetDefaultText(*Pin, Text);
	}
	else
	{
		Schema->TrySetDefaultValue(*Pin, Plain);
	}
	KismoTouched(Asset, false);
	return FString::Printf(TEXT("ok: %s.%s = %s"), *NodeName.ToString(), *PinName.ToString(), *Checked);
}

FString UKismoLibrary::SetNodeProperty(UObject* Asset, FName GraphName, FName NodeName, const FString& Property, const FString& Value)
{
	UEdGraph* Graph = nullptr;
	FString Error;
	UEdGraphNode* Node = KismoFindNodeIn(Asset, GraphName, NodeName, Graph, Error);
	if (!Node)
	{
		return Error;
	}
	UObject* Target = Node;
	UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node);
	if (MaterialNode && MaterialNode->MaterialExpression)
	{
		Target = MaterialNode->MaterialExpression;  // what the material editor's Details panel shows
	}
	Asset->Modify();
	const FString Result = KismoSetProperty(Target, Property, Value);
	if (!Result.StartsWith(TEXT("ok")))
	{
		return Result;
	}
	if (MaterialNode)
	{
		MaterialNode->ReconstructNode();  // title and pins follow the expression (e.g. a parameter's name)
	}
	else
	{
		Node->ReconstructNode();
	}
	KismoTouched(Asset, true);
	return Result;
}

// ---------------------------------------------------------------------------------------------------------------
// Pictures: a widget as it looks at runtime, a graph as the graph editor shows it
// ---------------------------------------------------------------------------------------------------------------
/** A picture to paste over the render (sRGB pixels, row by row). */
struct FKismoOverlay
{
	FIntRect Rect;
	TArray<FColor> Pixels;
};

static FString KismoSaveTarget(UTextureRenderTarget2D* Target, const FString& PngPath, const TArray<FKismoOverlay>* Overlays = nullptr)
{
	FlushRenderingCommands();
	FImage Image;
	if (!FImageUtils::GetRenderTargetImage(Target, Image))
	{
		return TEXT("Error: could not read the render target");
	}
	// The target holds linear colors (the renderer runs without gamma); encode them to sRGB exactly once
	Image.GammaSpace = EGammaSpace::Linear;
	FImage Encoded;
	Image.CopyTo(Encoded, ERawImageFormat::BGRA8, EGammaSpace::sRGB);
	if (Overlays)
	{
		TArrayView64<FColor> Out = Encoded.AsBGRA8();
		for (const FKismoOverlay& Overlay : *Overlays)
		{
			const int32 W = Overlay.Rect.Width();
			for (int32 Y = FMath::Max(0, Overlay.Rect.Min.Y); Y < FMath::Min(Encoded.SizeY, Overlay.Rect.Max.Y); ++Y)
			{
				for (int32 X = FMath::Max(0, Overlay.Rect.Min.X); X < FMath::Min(Encoded.SizeX, Overlay.Rect.Max.X); ++X)
				{
					FColor Pixel = Overlay.Pixels[(Y - Overlay.Rect.Min.Y) * W + (X - Overlay.Rect.Min.X)];
					Pixel.A = 255;
					Out[(int64)Y * Encoded.SizeX + X] = Pixel;
				}
			}
		}
	}
	IFileManager::Get().MakeDirectory(*FPaths::GetPath(PngPath), true);
	if (!FImageUtils::SaveImageByExtension(*PngPath, Encoded))
	{
		return FString::Printf(TEXT("Error: could not write %s"), *PngPath);
	}
	return FString::Printf(TEXT("ok: %s %dx%d"), *PngPath, Encoded.SizeX, Encoded.SizeY);
}

/** Draws a material node's preview like its swatch in the material editor, W x H sRGB pixels. */
static bool KismoDrawPreview(FMaterialRenderProxy* Proxy, int32 W, int32 H, TArray<FColor>& OutPixels)
{
	UTextureRenderTarget2D* Target = NewObject<UTextureRenderTarget2D>();
	Target->ClearColor = FLinearColor::Black;
	Target->InitCustomFormat(W, H, PF_B8G8R8A8, /*bInForceLinearGamma=*/true);  // the canvas applies the display gamma itself
	Target->UpdateResourceImmediate(true);
	FTextureRenderTargetResource* Resource = Target->GameThread_GetRenderTargetResource();
	if (!Resource)
	{
		return false;
	}
	FCanvas Canvas(Resource, nullptr, FGameTime(), GMaxRHIFeatureLevel);
	Canvas.Clear(FLinearColor::Black);
	FCanvasTileItem Tile(FVector2D::ZeroVector, Proxy, FVector2D(W, H));
	Canvas.DrawItem(Tile);
	Canvas.Flush_GameThread();
	FlushRenderingCommands();
	return Resource->ReadPixels(OutPixels) && OutPixels.Num() == W * H;
}

/** Lets the window renderer rasterize the vector icons the offscreen renderer asked for (it updates its atlases at the
 *  start of every DrawWindows, even with no windows to draw). */
static void KismoUpdateSlateAtlases()
{
	if (FSlateRenderer* SlateRenderer = FSlateApplication::Get().GetRenderer())
	{
		FSlateDrawBuffer& Buffer = SlateRenderer->AcquireDrawBuffer();
		SlateRenderer->DrawWindows(Buffer);
		SlateRenderer->ReleaseDrawBuffer(Buffer);
	}
	FlushRenderingCommands();
}

static bool KismoCanRender(FString& OutError)
{
	if (!GEditor || IsRunningCommandlet() || !FSlateApplication::IsInitialized() || !FApp::CanEverRender())
	{
		OutError = TEXT("Error: rendering needs the full editor (not a commandlet or -nullrhi)");
		return false;
	}
	return true;
}

FString UKismoLibrary::RenderWidget(UWidgetBlueprint* Blueprint, const FString& PngPath, int32 Width, int32 Height, FLinearColor Background)
{
	FString Error;
	if (!KismoCanRender(Error))
	{
		return Error;
	}
	if (!Blueprint || !Blueprint->GeneratedClass || !Blueprint->GeneratedClass->IsChildOf(UUserWidget::StaticClass()))
	{
		return TEXT("Error: not a compiled widget Blueprint");
	}
	UWorld* World = GEditor->GetEditorWorldContext().World();
	UUserWidget* Widget = CreateWidget<UUserWidget>(World, Blueprint->GeneratedClass.Get());
	if (!Widget)
	{
		return TEXT("Error: could not create the widget");
	}
	const FVector2D Size(FMath::Max(Width, 16), FMath::Max(Height, 16));
	TSharedRef<SWidget> Slate = Widget->TakeWidget();
	if (Background.A > 0.f)
	{
		// The renderer always clears to transparent, so the background is a border behind the widget
		Slate = SNew(SBorder)
			.BorderImage(FCoreStyle::Get().GetBrush("WhiteBrush"))
			.BorderBackgroundColor(Background)
			.Padding(0.f)
			[
				Slate
			];
	}
	FWidgetRenderer Renderer(/*bUseGammaCorrection=*/false, /*bInClearTarget=*/true);  // linear: the PNG writer encodes sRGB once
	UTextureRenderTarget2D* Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	// A few frames: the first one only lays the widgets out, later ones settle text and images
	for (int32 Frame = 0; Frame < 4; ++Frame)
	{
		Renderer.DrawWidget(Target, Slate, Size, 0.f);
		if (Frame == 0)
		{
			// The first frame asked for the images' textures: let them finish compiling (newer engines build them in
			// the background, so a quick render showed empty images) and stream them in fully
			FAssetCompilingManager::Get().FinishAllCompilation();
			IStreamingManager::Get().StreamAllResources(10.f);
			FlushRenderingCommands();
		}
		if (Frame == 1)
		{
			KismoUpdateSlateAtlases();  // vector images get rasterized for the frames after
		}
	}
	const FString Result = KismoSaveTarget(Target, PngPath);
	Widget->RemoveFromParent();
	Widget->MarkAsGarbage();
	return Result;
}

FString UKismoLibrary::RenderGraph(UObject* Asset, FName GraphName, const FString& PngPath, int32 MaxSize)
{
	FString Error;
	if (!KismoCanRender(Error))
	{
		return Error;
	}
	UEdGraph* Graph = KismoGraph(Asset, GraphName);
	if (!Graph)
	{
		return FString::Printf(TEXT("Error: no graph %s"), *GraphName.ToString());
	}
	if (Graph->Nodes.Num() == 0)
	{
		return TEXT("Error: the graph is empty");
	}
	MaxSize = FMath::Clamp(MaxSize, 256, 8192);

	// Material node previews only exist in an open material editor: open it (closed again below), render its graph
	// (the editor works on a copy of the material), and compile the previews' shaders before drawing
	UMaterial* Material = Cast<UMaterial>(Asset);
	UAssetEditorSubsystem* AssetEditors = (Material && GEditor) ? GEditor->GetEditorSubsystem<UAssetEditorSubsystem>() : nullptr;
	bool bCloseEditor = false;
	IMaterialEditor* MaterialEditor = nullptr;
	if (AssetEditors)
	{
		bCloseEditor = AssetEditors->FindEditorForAsset(Material, false) == nullptr;
		AssetEditors->OpenEditorForAsset(Material);
		TSharedPtr<IToolkit> Toolkit = FToolkitManager::Get().FindEditorForAsset(Material);
		MaterialEditor = Toolkit.IsValid() ? static_cast<IMaterialEditor*>(Toolkit.Get()) : nullptr;
		UMaterial* Copy = MaterialEditor ? Cast<UMaterial>(MaterialEditor->GetMaterialInterface()) : nullptr;
		if (Copy && Copy->MaterialGraph && Copy->MaterialGraph->Nodes.Num() > 0)
		{
			Graph = Copy->MaterialGraph;
			for (UEdGraphNode* Node : Graph->Nodes)
			{
				if (UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node))
				{
					if (MaterialNode->MaterialExpression)
					{
						MaterialEditor->GetExpressionPreview(MaterialNode->MaterialExpression);
					}
				}
			}
			if (GShaderCompilingManager)
			{
				GShaderCompilingManager->FinishAllCompilation();
			}
			FlushRenderingCommands();
		}
	}
	ON_SCOPE_EXIT
	{
		if (AssetEditors && bCloseEditor)
		{
			AssetEditors->CloseAllEditorsForAsset(Material);
		}
	};
	TSharedRef<SGraphEditor> Editor = SNew(SGraphEditor)
		.GraphToEdit(Graph)
		.IsEditable(false)
		.ShowGraphStateOverlay(false);
	FWidgetRenderer Renderer(/*bUseGammaCorrection=*/false, /*bInClearTarget=*/true);  // linear: the PNG writer encodes sRGB once

	// First frames on a large canvas so every node widget gets built and measured
	FVector2D Size(2048, 2048);
	UTextureRenderTarget2D* Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	Editor->SetViewLocation(FVector2D::ZeroVector, 1.f);
	if (SGraphPanel* Panel = Editor->GetGraphPanel())
	{
		Panel->Update();  // builds the node widgets (the editor does this on its first tick)
	}
	for (int32 Frame = 0; Frame < 3; ++Frame)
	{
		Renderer.DrawWidget(Target, Editor, Size, 0.1f);
	}

	// Frame all nodes: bounds in graph space, then one view at a zoom that fits MaxSize
	FSlateRect Bounds;
	bool bAny = false;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		FSlateRect Rect;
		if (Node && Editor->GetBoundsForNode(Node, Rect, 0.f))
		{
			Bounds = bAny ? Bounds.Expand(Rect) : Rect;
			bAny = true;
		}
	}
	if (!bAny)
	{
		return TEXT("Error: no node could be measured");
	}
	const float Margin = 48.f;
	const FVector2D Extent(Bounds.Right - Bounds.Left + 2 * Margin, Bounds.Bottom - Bounds.Top + 2 * Margin);
	const float Zoom = FMath::Min(1.f, MaxSize / FMath::Max(Extent.X, Extent.Y));
	Size = FVector2D(FMath::CeilToInt(Extent.X * Zoom), FMath::CeilToInt(Extent.Y * Zoom));
	Target = FWidgetRenderer::CreateTargetFor(Size, TF_Bilinear, false);
	Editor->SetViewLocation(FVector2D(Bounds.Left - Margin, Bounds.Top - Margin), Zoom);
	// Material previews compile their shaders when they are first drawn: draw, wait for the shaders, draw again
	const int32 Rounds = AssetEditors ? 4 : 1;
	for (int32 Round = 0; Round < Rounds; ++Round)
	{
		for (int32 Frame = 0; Frame < 6; ++Frame)
		{
			Renderer.DrawWidget(Target, Editor, Size, 0.1f);
		}
		if (AssetEditors && GShaderCompilingManager)
		{
			FlushRenderingCommands();
			GShaderCompilingManager->FinishAllCompilation();
			GShaderCompilingManager->ProcessAsyncResults(false, true);
			FlushRenderingCommands();
		}
	}
	// Vector icons (node title icons, the preview arrow) are drawn as white boxes until Slate has rasterized them,
	// which only the window renderer does (the offscreen one doesn't): let it run once with nothing to draw
	FlushAsyncLoading();
	for (int32 Round = 0; Round < 2; ++Round)
	{
		KismoUpdateSlateAtlases();
		for (int32 Frame = 0; Frame < 3; ++Frame)
		{
			Renderer.DrawWidget(Target, Editor, Size, 0.1f);
		}
	}

	// The swatches: the editor draws them with a custom Slate element that offscreen rendering leaves out (a white box
	// stays). Draw each node's preview material ourselves and paste it where the node's preview viewport was painted.
	TArray<FKismoOverlay> Overlays;
	SGraphPanel* Panel = MaterialEditor ? Editor->GetGraphPanel() : nullptr;
	for (UEdGraphNode* Node : Panel ? Graph->Nodes : TArray<UEdGraphNode*>())
	{
		UMaterialGraphNode* MaterialNode = Cast<UMaterialGraphNode>(Node);
		TSharedPtr<SGraphNode> NodeWidget = MaterialNode ? Panel->GetNodeWidgetFromGuid(MaterialNode->NodeGuid) : nullptr;
		FMaterialRenderProxy* Proxy = (NodeWidget.IsValid() && MaterialNode->MaterialExpression) ? MaterialEditor->GetExpressionPreview(MaterialNode->MaterialExpression) : nullptr;
		if (!Proxy)
		{
			continue;
		}
		TArray<TSharedRef<SWidget>> Todo = { NodeWidget.ToSharedRef() };
		while (Todo.Num() > 0)
		{
			TSharedRef<SWidget> Widget = Todo.Pop();
			if (Widget->GetType() == FName(TEXT("SViewport")))
			{
				const FGeometry& Geometry = Widget->GetPaintSpaceGeometry();
				const FVector2D Pos = Geometry.GetAbsolutePosition();
				const FVector2D PaintSize = Geometry.GetAbsoluteSize();
				FKismoOverlay Overlay;
				Overlay.Rect = FIntRect(FMath::RoundToInt(Pos.X), FMath::RoundToInt(Pos.Y), FMath::RoundToInt(Pos.X + PaintSize.X), FMath::RoundToInt(Pos.Y + PaintSize.Y));
				if (Overlay.Rect.Width() > 2 && Overlay.Rect.Height() > 2 && KismoDrawPreview(Proxy, Overlay.Rect.Width(), Overlay.Rect.Height(), Overlay.Pixels))
				{
					Overlays.Add(MoveTemp(Overlay));
				}
				continue;
			}
			FChildren* Children = Widget->GetChildren();
			for (int32 i = 0; Children && i < Children->Num(); ++i)
			{
				Todo.Add(Children->GetChildAt(i));
			}
		}
	}
	return KismoSaveTarget(Target, PngPath, &Overlays);
}
